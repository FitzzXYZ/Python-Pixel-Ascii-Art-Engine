"""media_io.py — Zero-dependency Windows image/video loader & synced MCI audio player."""

import atexit
import ctypes
import json
import os
import shutil
import struct
import subprocess
import tempfile
import wave
import winsound
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageOps, ImageSequence

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".gif", ".tif", ".tiff"}
VIDEO_EXTS = {".mp4", ".mov", ".avi", ".wmv", ".mkv", ".m4v", ".asf", ".mpeg", ".mpg", ".webm"}

_TEMP_DIRS = []


def _cleanup_temps():
    for d in list(_TEMP_DIRS):
        shutil.rmtree(d, ignore_errors=True)
    _TEMP_DIRS.clear()


atexit.register(_cleanup_temps)

# Native Windows Media Foundation sequential RGB32 + 16-bit PCM WAV extractor.
_MF_CSHARP = r"""
using System;
using System.IO;
using System.Runtime.InteropServices;

public static class MfMediaExtractor {
    [DllImport("mfplat.dll")] static extern int MFStartup(int version, int dwFlags);
    [DllImport("mfplat.dll")] static extern int MFShutdown();
    [DllImport("mfreadwrite.dll")] static extern int MFCreateSourceReaderFromURL(
        [MarshalAs(UnmanagedType.LPWStr)] string url, IntPtr attrs, out IMFSourceReader reader);
    [DllImport("mfplat.dll")] static extern int MFCreateMediaType(out IMFMediaType ppMFType);
    [DllImport("mfplat.dll")] static extern int MFCreateAttributes(out IMFAttributes ppMFAttributes, uint cInitialSize);

    // Full 30-slot IMFAttributes vtable required for IMFMediaType COM inheritance.
    [ComImport, Guid("2cd2d921-c447-44a7-a13c-4adabfc247e3"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IMFAttributes {
        [PreserveSig] int GetItem(ref Guid guidKey, IntPtr pValue);
        [PreserveSig] int GetItemType(ref Guid guidKey, out int pType);
        [PreserveSig] int CompareItem(ref Guid guidKey, IntPtr Value, out bool pbResult);
        [PreserveSig] int Compare(IntPtr pTheirs, int MatchType, out bool pbResult);
        [PreserveSig] int GetUINT32(ref Guid guidKey, out uint punValue);
        [PreserveSig] int GetUINT64(ref Guid guidKey, out ulong punValue);
        [PreserveSig] int GetDouble(ref Guid guidKey, out double pfValue);
        [PreserveSig] int GetGUID(ref Guid guidKey, out Guid pguidValue);
        [PreserveSig] int GetStringLength(ref Guid guidKey, out uint pcchLength);
        [PreserveSig] int GetString(ref Guid guidKey, IntPtr pwszValue, uint cchBufSize, out uint pcchLength);
        [PreserveSig] int GetAllocatedString(ref Guid guidKey, out IntPtr ppwszValue, out uint pcchLength);
        [PreserveSig] int GetBlobSize(ref Guid guidKey, out uint pcbBlobSize);
        [PreserveSig] int GetBlob(ref Guid guidKey, IntPtr pBuf, uint cbBufSize, out uint pcbBlobSize);
        [PreserveSig] int GetAllocatedBlob(ref Guid guidKey, out IntPtr ppBuf, out uint pcbSize);
        [PreserveSig] int GetUnknown(ref Guid guidKey, ref Guid riid, out IntPtr ppv);
        [PreserveSig] int SetItem(ref Guid guidKey, IntPtr Value);
        [PreserveSig] int DeleteItem(ref Guid guidKey);
        [PreserveSig] int DeleteAllItems();
        [PreserveSig] int SetUINT32(ref Guid guidKey, uint unValue);
        [PreserveSig] int SetUINT64(ref Guid guidKey, ulong unValue);
        [PreserveSig] int SetDouble(ref Guid guidKey, double fValue);
        [PreserveSig] int SetGUID(ref Guid guidKey, ref Guid guidValue);
        [PreserveSig] int SetString(ref Guid guidKey, [MarshalAs(UnmanagedType.LPWStr)] string wszValue);
        [PreserveSig] int SetBlob(ref Guid guidKey, IntPtr pBuf, uint cbBufSize);
        [PreserveSig] int SetUnknown(ref Guid guidKey, IntPtr pUnknown);
        [PreserveSig] int LockStore();
        [PreserveSig] int UnlockStore();
        [PreserveSig] int GetCount(out uint pcItems);
        [PreserveSig] int GetItemByIndex(uint unIndex, out Guid pguidKey, IntPtr pValue);
        [PreserveSig] int CopyAllItems(IntPtr pDest);
    }

    [ComImport, Guid("44ae0fa8-ea31-4109-8d2e-4cae4997c555"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IMFMediaType : IMFAttributes {
        [PreserveSig] new int GetItem(ref Guid guidKey, IntPtr pValue);
        [PreserveSig] new int GetItemType(ref Guid guidKey, out int pType);
        [PreserveSig] new int CompareItem(ref Guid guidKey, IntPtr Value, out bool pbResult);
        [PreserveSig] new int Compare(IntPtr pTheirs, int MatchType, out bool pbResult);
        [PreserveSig] new int GetUINT32(ref Guid guidKey, out uint punValue);
        [PreserveSig] new int GetUINT64(ref Guid guidKey, out ulong punValue);
        [PreserveSig] new int GetDouble(ref Guid guidKey, out double pfValue);
        [PreserveSig] new int GetGUID(ref Guid guidKey, out Guid pguidValue);
        [PreserveSig] new int GetStringLength(ref Guid guidKey, out uint pcchLength);
        [PreserveSig] new int GetString(ref Guid guidKey, IntPtr pwszValue, uint cchBufSize, out uint pcchLength);
        [PreserveSig] new int GetAllocatedString(ref Guid guidKey, out IntPtr ppwszValue, out uint pcchLength);
        [PreserveSig] new int GetBlobSize(ref Guid guidKey, out uint pcbBlobSize);
        [PreserveSig] new int GetBlob(ref Guid guidKey, IntPtr pBuf, uint cbBufSize, out uint pcbBlobSize);
        [PreserveSig] new int GetAllocatedBlob(ref Guid guidKey, out IntPtr ppBuf, out uint pcbSize);
        [PreserveSig] new int GetUnknown(ref Guid guidKey, ref Guid riid, out IntPtr ppv);
        [PreserveSig] new int SetItem(ref Guid guidKey, IntPtr Value);
        [PreserveSig] new int DeleteItem(ref Guid guidKey);
        [PreserveSig] new int DeleteAllItems();
        [PreserveSig] new int SetUINT32(ref Guid guidKey, uint unValue);
        [PreserveSig] new int SetUINT64(ref Guid guidKey, ulong unValue);
        [PreserveSig] new int SetDouble(ref Guid guidKey, double fValue);
        [PreserveSig] new int SetGUID(ref Guid guidKey, ref Guid guidValue);
        [PreserveSig] new int SetString(ref Guid guidKey, [MarshalAs(UnmanagedType.LPWStr)] string wszValue);
        [PreserveSig] new int SetBlob(ref Guid guidKey, IntPtr pBuf, uint cbBufSize);
        [PreserveSig] new int SetUnknown(ref Guid guidKey, IntPtr pUnknown);
        [PreserveSig] new int LockStore();
        [PreserveSig] new int UnlockStore();
        [PreserveSig] new int GetCount(out uint pcItems);
        [PreserveSig] new int GetItemByIndex(uint unIndex, out Guid pguidKey, IntPtr pValue);
        [PreserveSig] new int CopyAllItems(IntPtr pDest);
        [PreserveSig] int GetMajorType(out Guid pguidMajorType);
        [PreserveSig] int IsCompressedFormat(out bool pfCompressed);
        [PreserveSig] int IsEqual(IMFMediaType pIMediaType, out uint pdwFlags);
        [PreserveSig] int GetRepresentation(Guid guidRepresentation, out IntPtr ppvRepresentation);
        [PreserveSig] int FreeRepresentation(Guid guidRepresentation, IntPtr pvRepresentation);
    }

    [ComImport, Guid("70ae66f2-c809-4e4f-8915-bdcb406b7993"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IMFSourceReader {
        [PreserveSig] int GetStreamSelection(uint dwStreamIndex, out bool pfSelected);
        [PreserveSig] int SetStreamSelection(uint dwStreamIndex, bool fSelected);
        [PreserveSig] int GetNativeMediaType(uint dwStreamIndex, uint dwMediaTypeIndex, out IMFMediaType ppMediaType);
        [PreserveSig] int GetCurrentMediaType(uint dwStreamIndex, out IMFMediaType ppMediaType);
        [PreserveSig] int SetCurrentMediaType(uint dwStreamIndex, IntPtr pdwReserved, IMFMediaType pMediaType);
        [PreserveSig] int SetCurrentPosition(ref Guid guidTimeFormat, IntPtr varPosition);
        [PreserveSig] int ReadSample(uint dwStreamIndex, uint dwControlFlags, out uint pdwActualStreamIndex,
            out uint pdwStreamFlags, out long pllTimestamp, out IMFSample ppSample);
    }

    [ComImport, Guid("c40a00f2-b93a-4d80-ae8c-5a1c634f58e4"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IMFSample {
        void _0(); void _1(); void _2(); void _3(); void _4(); void _5(); void _6(); void _7(); void _8(); void _9();
        void _10(); void _11(); void _12(); void _13(); void _14(); void _15(); void _16(); void _17(); void _18(); void _19();
        void _20(); void _21(); void _22(); void _23(); void _24(); void _25(); void _26(); void _27(); void _28(); void _29();
        [PreserveSig] int GetSampleFlags(out uint pdwSampleFlags);
        [PreserveSig] int SetSampleFlags(uint dwSampleFlags);
        [PreserveSig] int GetSampleTime(out long phnsSampleTime);
        [PreserveSig] int SetSampleTime(long hnsSampleTime);
        [PreserveSig] int GetSampleDuration(out long phnsSampleDuration);
        [PreserveSig] int SetSampleDuration(long hnsSampleDuration);
        [PreserveSig] int GetBufferCount(out uint pdwBufferCount);
        [PreserveSig] int GetBufferByIndex(uint dwIndex, out IMFMediaBuffer ppBuffer);
        [PreserveSig] int ConvertToContiguousBuffer(out IMFMediaBuffer ppBuffer);
    }

    [ComImport, Guid("045fa593-8799-42b8-bc8d-8968c6453507"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IMFMediaBuffer {
        [PreserveSig] int Lock(out IntPtr ppbBuffer, out uint pcbMaxLength, out uint pcbCurrentLength);
        [PreserveSig] int Unlock();
        [PreserveSig] int GetCurrentLength(out uint pcbCurrentLength);
    }

    static readonly Guid MF_SOURCE_READER_ENABLE_VIDEO_PROCESSING = new Guid("fb394f3d-ccf1-42ee-bbb3-f9b845d5681d");
    static readonly Guid MF_MT_MAJOR_TYPE = new Guid("48eba18e-f8c9-4687-bf11-0a74c9f96a8f");
    static readonly Guid MF_MT_SUBTYPE = new Guid("f7e34c9a-42e8-4714-b74b-cb29d72c35e5");
    static readonly Guid MFMediaType_Video = new Guid("73646976-0000-0010-8000-00AA00389B71");
    static readonly Guid MFVideoFormat_RGB32 = new Guid("00000016-0000-0010-8000-00AA00389B71");
    static readonly Guid MFMediaType_Audio = new Guid("73647561-0000-0010-8000-00AA00389B71");
    static readonly Guid MFAudioFormat_PCM = new Guid("00000001-0000-0010-8000-00AA00389B71");
    static readonly Guid MF_MT_FRAME_SIZE = new Guid("1652c33d-d6b2-4012-b834-72030849a37d");
    static readonly Guid MF_MT_FRAME_RATE = new Guid("c459a2e8-3d2c-4e44-b132-fee5156c7bb0");
    static readonly Guid MF_MT_DEFAULT_STRIDE = new Guid("644b4e48-1e02-4516-b0eb-c01ca9d49ac6");
    static readonly Guid MF_MT_VIDEO_ROTATION = new Guid("c380465d-2271-428c-9b83-ecea3b4a85c1");
    static readonly Guid MF_MT_AUDIO_NUM_CHANNELS = new Guid("37e48bf5-645e-4c5b-89de-ada9e29b696a");
    static readonly Guid MF_MT_AUDIO_SAMPLES_PER_SECOND = new Guid("5faeeae7-0290-4c31-9e8a-c534f68d9dba");
    static readonly Guid MF_MT_AUDIO_BITS_PER_SAMPLE = new Guid("f2deb57f-40fa-4764-aa33-ed4f2d1ff669");

    static void ExtractAudio(string url, string wavPath, double maxSec, out bool hasAudio, out int sr, out int ch) {
        hasAudio = false; sr = 0; ch = 0;
        IMFSourceReader aReader = null;
        try {
            int hr = MFCreateSourceReaderFromURL(url, IntPtr.Zero, out aReader);
            if (hr != 0 || aReader == null) return;
            uint AUDIO = 0xFFFFFFFD;
            IMFMediaType pType;
            MFCreateMediaType(out pType);
            Guid gMaj = MF_MT_MAJOR_TYPE, gAud = MFMediaType_Audio;
            Guid gSub = MF_MT_SUBTYPE, gPcm = MFAudioFormat_PCM;
            Guid gBps = MF_MT_AUDIO_BITS_PER_SAMPLE;
            pType.SetGUID(ref gMaj, ref gAud);
            pType.SetGUID(ref gSub, ref gPcm);
            pType.SetUINT32(ref gBps, 16);
            hr = aReader.SetCurrentMediaType(AUDIO, IntPtr.Zero, pType);
            if (hr != 0) return;

            IMFMediaType cur;
            aReader.GetCurrentMediaType(AUDIO, out cur);
            uint uCh = 2, uSr = 48000, uBps = 16;
            Guid gCh = MF_MT_AUDIO_NUM_CHANNELS, gSr = MF_MT_AUDIO_SAMPLES_PER_SECOND;
            cur.GetUINT32(ref gCh, out uCh);
            cur.GetUINT32(ref gSr, out uSr);
            cur.GetUINT32(ref gBps, out uBps);
            if (uCh == 0 || uSr == 0 || uBps != 16) return;

            long maxHns = maxSec > 0 ? (long)(maxSec * 10000000.0) : long.MaxValue;
            long totalBytes = 0;
            byte[] tmp = new byte[65536];
            using (var fs = new FileStream(wavPath, FileMode.Create, FileAccess.Write)) {
                fs.Write(new byte[44], 0, 44);
                while (true) {
                    uint actual, flags; long ts; IMFSample sample;
                    hr = aReader.ReadSample(AUDIO, 0, out actual, out flags, out ts, out sample);
                    if (hr != 0 || (flags & 2) != 0) break;
                    if (sample == null) continue;
                    try {
                        if (ts > maxHns) break;
                        IMFMediaBuffer buf;
                        if (sample.ConvertToContiguousBuffer(out buf) == 0 && buf != null) {
                            try {
                                IntPtr ptr; uint maxL, curL;
                                if (buf.Lock(out ptr, out maxL, out curL) == 0) {
                                    try {
                                        if (curL > tmp.Length) tmp = new byte[curL];
                                        Marshal.Copy(ptr, tmp, 0, (int)curL);
                                        fs.Write(tmp, 0, (int)curL);
                                        totalBytes += curL;
                                    } finally { buf.Unlock(); }
                                }
                            } finally { Marshal.ReleaseComObject(buf); }
                        }
                    } finally { Marshal.ReleaseComObject(sample); }
                }
                if (totalBytes > 0) {
                    fs.Seek(0, SeekOrigin.Begin);
                    using (var bw = new BinaryWriter(fs)) {
                        bw.Write(new char[] { 'R', 'I', 'F', 'F' });
                        bw.Write((uint)(36 + totalBytes));
                        bw.Write(new char[] { 'W', 'A', 'V', 'E', 'f', 'm', 't', ' ' });
                        bw.Write((uint)16);
                        bw.Write((ushort)1);
                        bw.Write((ushort)uCh);
                        bw.Write((uint)uSr);
                        bw.Write((uint)(uSr * uCh * 2));
                        bw.Write((ushort)(uCh * 2));
                        bw.Write((ushort)16);
                        bw.Write(new char[] { 'd', 'a', 't', 'a' });
                        bw.Write((uint)totalBytes);
                    }
                    hasAudio = true; sr = (int)uSr; ch = (int)uCh;
                }
            }
            if (!hasAudio && File.Exists(wavPath)) File.Delete(wavPath);
        } catch {
            hasAudio = false;
            try { if (File.Exists(wavPath)) File.Delete(wavPath); } catch {}
        } finally {
            if (aReader != null) Marshal.ReleaseComObject(aReader);
        }
    }

    public static string Extract(string url, string rawRgbPath, string wavPath, int maxDim, int maxFrames, double targetFps) {
        MFStartup(0x00020070, 0);
        IMFSourceReader reader = null;
        try {
            IMFAttributes attrs;
            MFCreateAttributes(out attrs, 1);
            Guid gVp = MF_SOURCE_READER_ENABLE_VIDEO_PROCESSING;
            attrs.SetUINT32(ref gVp, 1);
            IntPtr pAttrs = Marshal.GetIUnknownForObject(attrs);
            int hr;
            try { hr = MFCreateSourceReaderFromURL(url, pAttrs, out reader); }
            finally { Marshal.Release(pAttrs); }
            if (hr != 0 || reader == null) throw new Exception("MFCreateSourceReaderFromURL failed: 0x" + hr.ToString("X"));

            uint VIDEO = 0xFFFFFFFC;
            IMFMediaType pType;
            MFCreateMediaType(out pType);
            Guid gMaj = MF_MT_MAJOR_TYPE, gVid = MFMediaType_Video;
            Guid gSub = MF_MT_SUBTYPE, gRgb = MFVideoFormat_RGB32;
            pType.SetGUID(ref gMaj, ref gVid);
            pType.SetGUID(ref gSub, ref gRgb);
            hr = reader.SetCurrentMediaType(VIDEO, IntPtr.Zero, pType);
            if (hr != 0) throw new Exception("SetCurrentMediaType(RGB32) failed: 0x" + hr.ToString("X"));

            IMFMediaType cur;
            reader.GetCurrentMediaType(VIDEO, out cur);
            Guid gSize = MF_MT_FRAME_SIZE, gRate = MF_MT_FRAME_RATE, gStride = MF_MT_DEFAULT_STRIDE, gRot = MF_MT_VIDEO_ROTATION;
            ulong fsize = 0, frate = 0;
            uint strideU = 0, rot = 0;
            cur.GetUINT64(ref gSize, out fsize);
            cur.GetUINT64(ref gRate, out frate);
            int hasStride = cur.GetUINT32(ref gStride, out strideU);
            cur.GetUINT32(ref gRot, out rot);

            int srcW = (int)(fsize >> 32), srcH = (int)(fsize & 0xFFFFFFFF);
            uint num = (uint)(frate >> 32), den = (uint)(frate & 0xFFFFFFFF);
            double srcFps = (num > 0 && den > 0) ? (double)num / den : 30.0;
            int stride = (hasStride == 0) ? unchecked((int)strideU) : srcW * 4;
            bool bottomUp = stride < 0;
            int absStride = Math.Abs(stride);
            if (absStride < srcW * 4) absStride = srcW * 4;

            double scale = Math.Min(1.0, (double)maxDim / Math.Max(srcW, srcH));
            int dstW = Math.Max(16, (int)Math.Round(srcW * scale));
            int dstH = Math.Max(16, (int)Math.Round(srcH * scale));

            double outFps = Math.Min(srcFps, targetFps > 0 ? targetFps : srcFps);
            long stepHns = (long)Math.Round(10000000.0 / Math.Max(1.0, outFps));
            long nextKeepTs = long.MinValue;
            long firstTs = -1, lastTs = 0;

            int[] x0Lut = new int[dstW], x1Lut = new int[dstW], xsLut = new int[dstW];
            for (int dx = 0; dx < dstW; dx++) {
                x0Lut[dx] = (dx * srcW) / dstW;
                x1Lut[dx] = Math.Max(x0Lut[dx] + 1, ((dx + 1) * srcW) / dstW);
                xsLut[dx] = Math.Max(1, (x1Lut[dx] - x0Lut[dx]) / 3);
            }
            int[] y0Lut = new int[dstH], y1Lut = new int[dstH], ysLut = new int[dstH];
            for (int dy = 0; dy < dstH; dy++) {
                y0Lut[dy] = (dy * srcH) / dstH;
                y1Lut[dy] = Math.Max(y0Lut[dy] + 1, ((dy + 1) * srcH) / dstH);
                ysLut[dy] = Math.Max(1, (y1Lut[dy] - y0Lut[dy]) / 3);
            }

            byte[] srcBuf = new byte[absStride * srcH];
            byte[] dstBuf = new byte[dstW * dstH * 3];
            int frameCount = 0;

            using (var fs = new FileStream(rawRgbPath, FileMode.Create, FileAccess.Write)) {
                while (frameCount < maxFrames) {
                    uint actual, flags; long ts; IMFSample sample;
                    hr = reader.ReadSample(VIDEO, 0, out actual, out flags, out ts, out sample);
                    if (hr != 0 || (flags & 2) != 0) break;
                    if (sample == null) continue;
                    try {
                        if (firstTs < 0) { firstTs = ts; nextKeepTs = ts; }
                        if (ts + stepHns / 4 < nextKeepTs) continue;
                        nextKeepTs = (ts > nextKeepTs + stepHns) ? ts + stepHns : nextKeepTs + stepHns;
                        lastTs = ts;

                        IMFMediaBuffer buf;
                        if (sample.ConvertToContiguousBuffer(out buf) == 0 && buf != null) {
                            try {
                                IntPtr ptr; uint maxL, curL;
                                if (buf.Lock(out ptr, out maxL, out curL) == 0) {
                                    try {
                                        int need = Math.Min((int)curL, srcBuf.Length);
                                        if (need >= absStride * srcH) {
                                            Marshal.Copy(ptr, srcBuf, 0, absStride * srcH);
                                            int di = 0;
                                            for (int dy = 0; dy < dstH; dy++) {
                                                int y0 = y0Lut[dy], y1 = y1Lut[dy], ys = ysLut[dy];
                                                for (int dx = 0; dx < dstW; dx++) {
                                                    int x0 = x0Lut[dx], x1 = x1Lut[dx], xs = xsLut[dx];
                                                    int rS = 0, gS = 0, bS = 0, cnt = 0;
                                                    for (int sy = y0; sy < y1; sy += ys) {
                                                        int row = (bottomUp ? (srcH - 1 - sy) : sy) * absStride;
                                                        for (int sx = x0; sx < x1; sx += xs) {
                                                            int si = row + sx * 4;
                                                            bS += srcBuf[si];
                                                            gS += srcBuf[si + 1];
                                                            rS += srcBuf[si + 2];
                                                            cnt++;
                                                        }
                                                    }
                                                    dstBuf[di++] = (byte)(rS / cnt);
                                                    dstBuf[di++] = (byte)(gS / cnt);
                                                    dstBuf[di++] = (byte)(bS / cnt);
                                                }
                                            }
                                            fs.Write(dstBuf, 0, dstBuf.Length);
                                            frameCount++;
                                        }
                                    } finally { buf.Unlock(); }
                                }
                            } finally { Marshal.ReleaseComObject(buf); }
                        }
                    } finally { Marshal.ReleaseComObject(sample); }
                }
            }

            double durSec = (frameCount > 1 && lastTs > firstTs)
                ? (lastTs - firstTs) / 10000000.0 + (1.0 / Math.Max(1.0, outFps))
                : frameCount / Math.Max(1.0, outFps);
            double effFps = (durSec > 0.05 && frameCount > 1) ? frameCount / durSec : outFps;

            bool hasAudio; int sr, ch;
            ExtractAudio(url, wavPath, durSec + 0.25, out hasAudio, out sr, out ch);

            return string.Format(System.Globalization.CultureInfo.InvariantCulture,
                "{{\"w\":{0},\"h\":{1},\"src_w\":{2},\"src_h\":{3},\"frames\":{4},\"fps\":{5:F4},\"src_fps\":{6:F4},\"dur\":{7:F4},\"rot\":{8},\"has_audio\":{9},\"sr\":{10},\"ch\":{11}}}",
                dstW, dstH, srcW, srcH, frameCount, effFps, srcFps, durSec, rot, hasAudio ? "true" : "false", sr, ch);
        } finally {
            if (reader != null) Marshal.ReleaseComObject(reader);
            MFShutdown();
        }
    }
}
"""


@dataclass
class MediaClip:
    frames: np.ndarray  # (N, H, W, 3) uint8 RGB
    fps: float
    duration: float
    is_still: bool
    source_path: str
    audio_path: str | None = None
    audio_env: np.ndarray | None = None  # 30Hz normalized 0..1 audio beat/RMS envelope
    src_size: tuple[int, int] = (0, 0)
    _temp_dir: str | None = None

    @property
    def height(self) -> int:
        return int(self.frames.shape[1])

    @property
    def width(self) -> int:
        return int(self.frames.shape[2])

    @property
    def count(self) -> int:
        return int(self.frames.shape[0])

    def frame_at(self, t: float) -> np.ndarray:
        if self.count <= 1:
            return self.frames[0]
        idx = int((t % max(self.duration, 1e-3)) * self.fps) % self.count
        return self.frames[idx]

    def energy_at(self, t: float) -> float:
        if self.audio_env is None or len(self.audio_env) == 0:
            return 0.0
        pos = (t % max(self.duration, 1e-3)) / max(self.duration, 1e-3)
        idx = min(len(self.audio_env) - 1, max(0, int(pos * len(self.audio_env))))
        return float(self.audio_env[idx])

    def close(self):
        if self._temp_dir and os.path.isdir(self._temp_dir):
            shutil.rmtree(self._temp_dir, ignore_errors=True)
            if self._temp_dir in _TEMP_DIRS:
                _TEMP_DIRS.remove(self._temp_dir)
            self._temp_dir = None


def _fit_size(w: int, h: int, max_dim: int) -> tuple[int, int]:
    scale = min(1.0, max_dim / max(w, h, 1))
    return max(16, int(round(w * scale))), max(16, int(round(h * scale)))


def load_image(path: str, max_dim: int = 320, max_frames: int = 360) -> MediaClip:
    """Load static or animated image (PNG/JPG/WEBP/GIF/BMP) as RGB uint8 frames."""
    with Image.open(path) as im:
        src_size = im.size
        n_frames = getattr(im, "n_frames", 1)
        if n_frames <= 1:
            rgb = ImageOps.exif_transpose(im).convert("RGB")
            src_size = rgb.size
            dw, dh = _fit_size(rgb.width, rgb.height, max_dim)
            if (dw, dh) != rgb.size:
                rgb = rgb.resize((dw, dh), Image.Resampling.LANCZOS)
            arr = np.asarray(rgb, dtype=np.uint8)[None, ...]
            return MediaClip(arr, fps=30.0, duration=10.0, is_still=True, source_path=path, src_size=src_size)

        frames = []
        durations = []
        step = max(1, n_frames // max_frames)
        for i, fr in enumerate(ImageSequence.Iterator(im)):
            if i % step != 0:
                continue
            rgb = fr.convert("RGB")
            dw, dh = _fit_size(rgb.width, rgb.height, max_dim)
            if (dw, dh) != rgb.size:
                rgb = rgb.resize((dw, dh), Image.Resampling.LANCZOS)
            frames.append(np.asarray(rgb, dtype=np.uint8))
            durations.append(max(20, int(fr.info.get("duration", 67))) * step)
            if len(frames) >= max_frames:
                break
        arr = np.stack(frames, axis=0)
        avg_ms = float(np.mean(durations)) if durations else 67.0
        fps = min(60.0, max(1.0, 1000.0 / avg_ms))
        return MediaClip(arr, fps=fps, duration=len(frames) / fps, is_still=False, source_path=path, src_size=src_size)


def _compute_audio_envelope(wav_path: str | None, env_fps: int = 30) -> np.ndarray | None:
    """Compute smooth 0..1 audio loudness envelope for audio-reactive cinematic glow."""
    if not wav_path or not os.path.exists(wav_path):
        return None
    try:
        with wave.open(wav_path, "rb") as w:
            ch, sw, sr, nf = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
            if sw != 2 or sr <= 0 or nf <= 0:
                return None
            raw = w.readframes(nf)
        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
        if ch > 1:
            samples = samples[: (samples.size // ch) * ch].reshape(-1, ch).mean(axis=1)
        hop = max(1, sr // env_fps)
        n_bins = max(1, samples.size // hop)
        chunks = samples[: n_bins * hop].reshape(n_bins, hop)
        rms = np.sqrt(np.mean(chunks * chunks, axis=1))
        peak = float(np.percentile(rms, 96)) if rms.size > 4 else float(rms.max())
        if peak < 1e-3:
            return None
        norm = np.clip(rms / peak, 0.0, 1.0)
        # Light 3-tap temporal smoothing prevents harsh flickering on transients.
        if norm.size >= 3:
            norm = np.convolve(np.pad(norm, 1, mode="edge"), [0.25, 0.5, 0.25], mode="valid")
        return norm.astype(np.float32)
    except Exception:
        return None


def load_video(path: str, max_dim: int = 280, max_frames: int = 750, target_fps: float = 30.0) -> MediaClip:
    """Decode video frames & PCM audio via built-in Windows Media Foundation (no ffmpeg)."""
    # shortcut: caps decode at max_frames (default 25s @ 30fps) in RAM; stream chunked reads for feature-length videos.
    abs_path = os.path.abspath(path)
    tmp_dir = tempfile.mkdtemp(prefix="pixascii_")
    _TEMP_DIRS.append(tmp_dir)
    cs_path = os.path.join(tmp_dir, "mf_extract.cs")
    raw_path = os.path.join(tmp_dir, "frames.rgb")
    wav_path = os.path.join(tmp_dir, "audio.wav")
    ps_path = os.path.join(tmp_dir, "run.ps1")

    with open(cs_path, "w", encoding="utf-8") as f:
        f.write(_MF_CSHARP)

    def _ps_q(s: str) -> str:
        return "'" + s.replace("'", "''") + "'"

    ps_script = (
        "$ErrorActionPreference = 'Stop'\n"
        f"$code = Get-Content -Raw -LiteralPath {_ps_q(cs_path)}\n"
        "Add-Type -TypeDefinition $code\n"
        f"$res = [MfMediaExtractor]::Extract({_ps_q(abs_path)}, {_ps_q(raw_path)}, {_ps_q(wav_path)}, {int(max_dim)}, {int(max_frames)}, {float(target_fps)})\n"
        "Write-Output $res\n"
    )
    with open(ps_path, "w", encoding="utf-8") as f:
        f.write(ps_script)

    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps_path],
        capture_output=True,
        text=True,
        creationflags=flags,
        timeout=180,
    )
    if proc.returncode != 0:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise RuntimeError(f"Video decode failed: {proc.stderr.strip() or proc.stdout.strip()}")

    lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip().startswith("{")]
    if not lines:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise RuntimeError(f"Unexpected decoder output: {proc.stdout[:300]}")
    meta = json.loads(lines[-1])
    w, h, n = int(meta["w"]), int(meta["h"]), int(meta["frames"])
    if n <= 0:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise RuntimeError("No decodable video frames found in file.")

    arr = np.fromfile(raw_path, dtype=np.uint8)
    expected = n * h * w * 3
    if arr.size < expected:
        n = arr.size // (h * w * 3)
        arr = arr[: n * h * w * 3]
    arr = arr.reshape((n, h, w, 3))

    # Apply container rotation metadata (90/180/270 deg clockwise) if present.
    rot = int(meta.get("rot", 0)) % 360
    if rot in (90, 180, 270):
        arr = np.ascontiguousarray(np.rot90(arr, k=-(rot // 90), axes=(1, 2)))

    try:
        os.remove(raw_path)
    except OSError:
        pass

    audio_path = wav_path if meta.get("has_audio") and os.path.exists(wav_path) else None
    audio_env = _compute_audio_envelope(audio_path)
    fps = float(meta["fps"]) if meta.get("fps", 0) > 0.5 else 30.0
    dur = float(meta["dur"]) if meta.get("dur", 0) > 0.05 else n / fps
    return MediaClip(
        frames=arr,
        fps=fps,
        duration=dur,
        is_still=False,
        source_path=abs_path,
        audio_path=audio_path,
        audio_env=audio_env,
        src_size=(int(meta["src_w"]), int(meta["src_h"])),
        _temp_dir=tmp_dir,
    )


def load_media(path: str, max_dim: int = 280, max_frames: int = 750, target_fps: float = 30.0) -> MediaClip:
    """Auto-detect image vs video and load into a MediaClip."""
    if not os.path.isfile(path):
        raise FileNotFoundError(f"File not found: {path}")
    ext = os.path.splitext(path)[1].lower()
    if ext in IMAGE_EXTS:
        return load_image(path, max_dim=max(320, max_dim), max_frames=max_frames)
    if ext in VIDEO_EXTS:
        return load_video(path, max_dim=max_dim, max_frames=max_frames, target_fps=target_fps)
    try:
        return load_image(path, max_dim=max(320, max_dim), max_frames=max_frames)
    except Exception:
        return load_video(path, max_dim=max_dim, max_frames=max_frames, target_fps=target_fps)


class AudioPlayer:
    """Gapless Windows MCI audio player with hardware position sync & winsound fallback."""

    _next_id = 1

    def __init__(self, wav_path: str | None = None, duration: float = 10.0, muted: bool = False):
        self.alias = f"pixart_bgm_{AudioPlayer._next_id}"
        AudioPlayer._next_id += 1
        self.wav_path = wav_path
        self.duration = max(0.1, float(duration))
        self.muted = muted or (wav_path is None)
        self.paused = False
        self.mode = None
        self.length_ms = int(round(self.duration * 1000.0))
        self._buf = ctypes.create_unicode_buffer(128)
        try:
            self._winmm = ctypes.windll.winmm
        except Exception:
            self._winmm = None
        if not self.muted:
            self.start(0.0)

    def _mci(self, cmd: str):
        if self._winmm is None:
            return -1, ""
        err = self._winmm.mciSendStringW(cmd, self._buf, 128, 0)
        return err, self._buf.value

    def load(self, wav_path: str | None, duration: float, muted: bool | None = None):
        self.stop()
        self.wav_path = wav_path
        self.duration = max(0.1, float(duration))
        self.length_ms = int(round(self.duration * 1000.0))
        if muted is not None:
            self.muted = muted
        if wav_path is None:
            self.mode = None
            return
        if not self.muted and not self.paused:
            self.start(0.0)

    def start(self, pos_sec: float = 0.0):
        if not self.wav_path or not os.path.exists(self.wav_path):
            return
        self.stop()
        pos_ms = int(round((pos_sec % self.duration) * 1000.0))
        if self._winmm is not None:
            err, _ = self._mci(f'open "{self.wav_path}" type mpegvideo alias {self.alias}')
            if err == 0:
                err_l, val = self._mci(f"status {self.alias} length")
                if err_l == 0 and val.isdigit() and int(val) > 0:
                    self.length_ms = int(val)
                self._mci(f"setaudio {self.alias} volume to 900")
                err_p, _ = self._mci(f"play {self.alias} from {pos_ms % max(1, self.length_ms)} repeat")
                if err_p == 0:
                    self.mode = "mci"
                    self.muted = False
                    self.paused = False
                    return
                self._mci(f"close {self.alias}")
        try:
            winsound.PlaySound(self.wav_path, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_LOOP)
            self.mode = "winsound"
            self.muted = False
            self.paused = False
        except Exception:
            self.mode = None
            self.muted = True

    def position_sec(self) -> float | None:
        if self.mode == "mci" and not self.muted and not self.paused:
            err, val = self._mci(f"status {self.alias} position")
            if err == 0 and val.isdigit():
                return (int(val) % max(1, self.length_ms)) / 1000.0
        return None

    def set_paused(self, pause: bool):
        self.paused = pause
        if self.muted or self.mode is None:
            return
        if self.mode == "mci":
            self._mci(f"pause {self.alias}" if pause else f"resume {self.alias}")
        elif self.mode == "winsound":
            if pause:
                winsound.PlaySound(None, winsound.SND_PURGE)
            else:
                winsound.PlaySound(self.wav_path, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_LOOP)

    def seek(self, pos_sec: float):
        if self.mode != "mci" or self.muted or not self.wav_path:
            return
        pos_ms = int(round((pos_sec % self.duration) * 1000.0)) % max(1, self.length_ms)
        if self.paused:
            self._mci(f"seek {self.alias} to {pos_ms}")
        else:
            self._mci(f"play {self.alias} from {pos_ms} repeat")

    def toggle_mute(self, t_now: float) -> bool:
        if not self.wav_path:
            self.muted = not self.muted
            return not self.muted
        if self.muted:
            self.muted = False
            if not self.paused:
                self.start(t_now)
        else:
            self.muted = True
            self.stop()
        return not self.muted

    def stop(self):
        if self.mode == "mci":
            self._mci(f"stop {self.alias}")
            self._mci(f"close {self.alias}")
        elif self.mode == "winsound":
            try:
                winsound.PlaySound(None, winsound.SND_PURGE)
            except Exception:
                pass
        self.mode = None


def verify_wav(path: str) -> tuple[int, int, float]:
    """Return (channels, framerate, duration_sec) for sanity checks."""
    with wave.open(path, "rb") as w:
        ch, sr, nf = w.getnchannels(), w.getframerate(), w.getnframes()
        return ch, sr, nf / max(1, sr)
