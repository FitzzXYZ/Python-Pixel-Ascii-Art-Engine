"""media_io.py — Windows Media Foundation image/video/webcam I/O, H.264+AAC MP4 writer & MCI audio."""

import atexit
import ctypes
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import wave
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageOps, ImageSequence

try:
    import winsound
except ImportError:
    winsound = None

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".gif", ".tif", ".tiff"}
VIDEO_EXTS = {".mp4", ".mov", ".avi", ".wmv", ".mkv", ".m4v", ".asf", ".mpeg", ".mpg", ".webm"}
IS_WIN = sys.platform == "win32"

_TEMP_DIRS = []


def _cleanup_temps():
    for d in list(_TEMP_DIRS):
        shutil.rmtree(d, ignore_errors=True)
    _TEMP_DIRS.clear()


atexit.register(_cleanup_temps)


# Shared native Windows Media Foundation C# helper (Video/Audio Decode, H.264+AAC MP4 Encode, Live Webcam).
_MF_CSHARP = r"""
using System;
using System.IO;
using System.Runtime.InteropServices;

public static class MfEngine {
    [DllImport("mfplat.dll")] static extern int MFStartup(int version, int dwFlags);
    [DllImport("mfplat.dll")] static extern int MFShutdown();
    [DllImport("mfplat.dll")] static extern int MFCreateMediaType(out IMFMediaType ppMFType);
    [DllImport("mfplat.dll")] static extern int MFCreateAttributes(out IMFAttributes ppMFAttributes, uint cInitialSize);
    [DllImport("mfplat.dll")] static extern int MFCreateSample(out IMFSample ppIMFSample);
    [DllImport("mfplat.dll")] static extern int MFCreateMemoryBuffer(uint cbMaxLength, out IMFMediaBuffer ppBuffer);
    [DllImport("mfreadwrite.dll")] static extern int MFCreateSourceReaderFromURL(
        [MarshalAs(UnmanagedType.LPWStr)] string url, IntPtr attrs, out IMFSourceReader reader);
    [DllImport("mfreadwrite.dll")] static extern int MFCreateSourceReaderFromMediaSource(
        IntPtr pMediaSource, IntPtr attrs, out IMFSourceReader reader);
    [DllImport("mfreadwrite.dll")] static extern int MFCreateSinkWriterFromURL(
        [MarshalAs(UnmanagedType.LPWStr)] string url, IntPtr pByteStream, IntPtr attrs, out IMFSinkWriter writer);
    [DllImport("mf.dll")] static extern int MFEnumDeviceSources(
        IMFAttributes pAttributes, out IntPtr pppSourceActivate, out uint pcSourceActivate);

    // Full 30-slot IMFAttributes vtable required for IMFMediaType & IMFActivate COM inheritance.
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

    [ComImport, Guid("7fee9e9a-4a89-47a6-899c-b6a53a70fb67"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IMFActivate : IMFAttributes {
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
        [PreserveSig] int ActivateObject(ref Guid riid, out IntPtr ppv);
        [PreserveSig] int ShutdownObject();
        [PreserveSig] int DetachObject();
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

    [ComImport, Guid("3137f1cd-fe5e-4805-a5d8-fb477448cb3d"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IMFSinkWriter {
        [PreserveSig] int AddStream(IMFMediaType pTargetMediaType, out uint pdwStreamIndex);
        [PreserveSig] int SetInputMediaType(uint dwStreamIndex, IMFMediaType pInputMediaType, IntPtr pEncodingParameters);
        [PreserveSig] int BeginWriting();
        [PreserveSig] int WriteSample(uint dwStreamIndex, IMFSample pSample);
        [PreserveSig] int SendStreamTick(uint dwStreamIndex, long llTimestamp);
        [PreserveSig] int PlaceMarker(int dwMarkerType, uint dwStreamIndex, IntPtr pvContext);
        [PreserveSig] int NotifyEndOfSegment(uint dwStreamIndex);
        [PreserveSig] int Flush(uint dwStreamIndex);
        [PreserveSig] int Finalize();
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
        [PreserveSig] int AddBuffer(IMFMediaBuffer pBuffer);
    }

    [ComImport, Guid("045fa593-8799-42b8-bc8d-8968c6453507"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IMFMediaBuffer {
        [PreserveSig] int Lock(out IntPtr ppbBuffer, out uint pcbMaxLength, out uint pcbCurrentLength);
        [PreserveSig] int Unlock();
        [PreserveSig] int GetCurrentLength(out uint pcbCurrentLength);
        [PreserveSig] int SetCurrentLength(uint cbCurrentLength);
    }

    static readonly Guid MF_SOURCE_READER_ENABLE_VIDEO_PROCESSING = new Guid("fb394f3d-ccf1-42ee-bbb3-f9b845d5681d");
    static readonly Guid MF_MT_MAJOR_TYPE = new Guid("48eba18e-f8c9-4687-bf11-0a74c9f96a8f");
    static readonly Guid MF_MT_SUBTYPE = new Guid("f7e34c9a-42e8-4714-b74b-cb29d72c35e5");
    static readonly Guid MFMediaType_Video = new Guid("73646976-0000-0010-8000-00AA00389B71");
    static readonly Guid MFVideoFormat_RGB32 = new Guid("00000016-0000-0010-8000-00AA00389B71");
    static readonly Guid MFVideoFormat_H264 = new Guid("34363248-0000-0010-8000-00AA00389B71");
    static readonly Guid MFMediaType_Audio = new Guid("73647561-0000-0010-8000-00AA00389B71");
    static readonly Guid MFAudioFormat_PCM = new Guid("00000001-0000-0010-8000-00AA00389B71");
    static readonly Guid MFAudioFormat_AAC = new Guid("00001610-0000-0010-8000-00AA00389B71");
    static readonly Guid MF_MT_FRAME_SIZE = new Guid("1652c33d-d6b2-4012-b834-72030849a37d");
    static readonly Guid MF_MT_FRAME_RATE = new Guid("c459a2e8-3d2c-4e44-b132-fee5156c7bb0");
    static readonly Guid MF_MT_PIXEL_ASPECT_RATIO = new Guid("c6376a1e-8d0a-4027-be45-6d9a0ad39bb6");
    static readonly Guid MF_MT_AVG_BITRATE = new Guid("20332624-fb0d-4d9e-bd0d-cbf6786c102e");
    static readonly Guid MF_MT_INTERLACE_MODE = new Guid("e2724bb8-e676-4806-b4b2-a8d6efb44ccd");
    static readonly Guid MF_MT_DEFAULT_STRIDE = new Guid("644b4e48-1e02-4516-b0eb-c01ca9d49ac6");
    static readonly Guid MF_MT_VIDEO_ROTATION = new Guid("c380465d-2271-428c-9b83-ecea3b4a85c1");
    static readonly Guid MF_MT_AUDIO_NUM_CHANNELS = new Guid("37e48bf5-645e-4c5b-89de-ada9e29b696a");
    static readonly Guid MF_MT_AUDIO_SAMPLES_PER_SECOND = new Guid("5faeeae7-0290-4c31-9e8a-c534f68d9dba");
    static readonly Guid MF_MT_AUDIO_BITS_PER_SAMPLE = new Guid("f2deb57f-40fa-4764-aa33-ed4f2d1ff669");
    static readonly Guid MF_MT_AUDIO_AVG_BYTES_PER_SECOND = new Guid("1aab75c8-cfef-451c-ab95-ac034b8e1731");
    static readonly Guid MF_MT_AUDIO_BLOCK_ALIGNMENT = new Guid("322de230-9eeb-43bd-ab7a-ff412251541d");
    static readonly Guid MF_DEVSOURCE_ATTRIBUTE_SOURCE_TYPE = new Guid("c60ac5fe-252a-478f-a0ef-bc8fa5f7cad3");
    static readonly Guid MF_DEVSOURCE_ATTRIBUTE_SOURCE_TYPE_VIDCAP_GUID = new Guid("8ac3587a-4ae7-42d8-99e0-0a6013eef90f");
    static readonly Guid MF_DEVSOURCE_ATTRIBUTE_FRIENDLY_NAME = new Guid("60d0e559-52f8-4fa2-bbce-acdb34a8ec01");
    static readonly Guid IID_IMFMediaSource = new Guid("279a808d-aec7-40c8-9c6b-a6b492c78a66");

    static ulong Pack(uint hi, uint lo) { return ((ulong)hi << 32) | lo; }

    static void ExtractAudio(string url, string wavPath, double maxSec, out bool hasAudio, out int sr, out int ch) {
        hasAudio = false; sr = 0; ch = 0;
        IMFSourceReader aReader = null;
        try {
            int hr = MFCreateSourceReaderFromURL(url, IntPtr.Zero, out aReader);
            if (hr != 0 || aReader == null) return;
            uint AUDIO = 0xFFFFFFFD;
            IMFMediaType pType; MFCreateMediaType(out pType);
            Guid gMaj = MF_MT_MAJOR_TYPE, gAud = MFMediaType_Audio;
            Guid gSub = MF_MT_SUBTYPE, gPcm = MFAudioFormat_PCM, gBps = MF_MT_AUDIO_BITS_PER_SAMPLE;
            pType.SetGUID(ref gMaj, ref gAud);
            pType.SetGUID(ref gSub, ref gPcm);
            pType.SetUINT32(ref gBps, 16);
            if (aReader.SetCurrentMediaType(AUDIO, IntPtr.Zero, pType) != 0) return;

            IMFMediaType cur; aReader.GetCurrentMediaType(AUDIO, out cur);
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
                        bw.Write((uint)16); bw.Write((ushort)1); bw.Write((ushort)uCh);
                        bw.Write((uint)uSr); bw.Write((uint)(uSr * uCh * 2));
                        bw.Write((ushort)(uCh * 2)); bw.Write((ushort)16);
                        bw.Write(new char[] { 'd', 'a', 't', 'a' }); bw.Write((uint)totalBytes);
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

    static void BoxDownsampleBGRAtoRGB(byte[] srcBuf, int srcW, int srcH, int absStride, bool bottomUp,
                                       byte[] dstBuf, int dstW, int dstH,
                                       int[] x0L, int[] x1L, int[] xsL, int[] y0L, int[] y1L, int[] ysL) {
        int di = 0;
        for (int dy = 0; dy < dstH; dy++) {
            int y0 = y0L[dy], y1 = y1L[dy], ys = ysL[dy];
            for (int dx = 0; dx < dstW; dx++) {
                int x0 = x0L[dx], x1 = x1L[dx], xs = xsL[dx];
                int rS = 0, gS = 0, bS = 0, cnt = 0;
                for (int sy = y0; sy < y1; sy += ys) {
                    int row = (bottomUp ? (srcH - 1 - sy) : sy) * absStride;
                    for (int sx = x0; sx < x1; sx += xs) {
                        int si = row + sx * 4;
                        bS += srcBuf[si]; gS += srcBuf[si + 1]; rS += srcBuf[si + 2]; cnt++;
                    }
                }
                dstBuf[di++] = (byte)(rS / cnt);
                dstBuf[di++] = (byte)(gS / cnt);
                dstBuf[di++] = (byte)(bS / cnt);
            }
        }
    }

    public static string Extract(string url, string rawRgbPath, string wavPath, int maxDim, int maxFrames, double targetFps) {
        MFStartup(0x00020070, 0);
        IMFSourceReader reader = null;
        try {
            IMFAttributes attrs; MFCreateAttributes(out attrs, 1);
            Guid gVp = MF_SOURCE_READER_ENABLE_VIDEO_PROCESSING;
            attrs.SetUINT32(ref gVp, 1);
            IntPtr pAttrs = Marshal.GetIUnknownForObject(attrs);
            int hr;
            try { hr = MFCreateSourceReaderFromURL(url, pAttrs, out reader); }
            finally { Marshal.Release(pAttrs); }
            if (hr != 0 || reader == null) throw new Exception("MFCreateSourceReaderFromURL failed: 0x" + hr.ToString("X"));

            uint VIDEO = 0xFFFFFFFC;
            IMFMediaType pType; MFCreateMediaType(out pType);
            Guid gMaj = MF_MT_MAJOR_TYPE, gVid = MFMediaType_Video, gSub = MF_MT_SUBTYPE, gRgb = MFVideoFormat_RGB32;
            pType.SetGUID(ref gMaj, ref gVid); pType.SetGUID(ref gSub, ref gRgb);
            hr = reader.SetCurrentMediaType(VIDEO, IntPtr.Zero, pType);
            if (hr != 0) throw new Exception("SetCurrentMediaType(RGB32) failed: 0x" + hr.ToString("X"));

            IMFMediaType cur; reader.GetCurrentMediaType(VIDEO, out cur);
            Guid gSize = MF_MT_FRAME_SIZE, gRate = MF_MT_FRAME_RATE, gStride = MF_MT_DEFAULT_STRIDE, gRot = MF_MT_VIDEO_ROTATION;
            ulong fsize = 0, frate = 0; uint strideU = 0, rot = 0;
            cur.GetUINT64(ref gSize, out fsize); cur.GetUINT64(ref gRate, out frate);
            int hasStride = cur.GetUINT32(ref gStride, out strideU);
            cur.GetUINT32(ref gRot, out rot);

            int srcW = (int)(fsize >> 32), srcH = (int)(fsize & 0xFFFFFFFF);
            uint num = (uint)(frate >> 32), den = (uint)(frate & 0xFFFFFFFF);
            double srcFps = (num > 0 && den > 0) ? (double)num / den : 30.0;
            int stride = (hasStride == 0) ? unchecked((int)strideU) : srcW * 4;
            bool bottomUp = stride < 0;
            int absStride = Math.Max(srcW * 4, Math.Abs(stride));

            double scale = Math.Min(1.0, (double)maxDim / Math.Max(srcW, srcH));
            int dstW = Math.Max(16, (int)Math.Round(srcW * scale));
            int dstH = Math.Max(16, (int)Math.Round(srcH * scale));

            double outFps = Math.Min(srcFps, targetFps > 0 ? targetFps : srcFps);
            long stepHns = (long)Math.Round(10000000.0 / Math.Max(1.0, outFps));
            long nextKeepTs = long.MinValue, firstTs = -1, lastTs = 0;

            int[] x0L = new int[dstW], x1L = new int[dstW], xsL = new int[dstW];
            for (int dx = 0; dx < dstW; dx++) {
                x0L[dx] = (dx * srcW) / dstW; x1L[dx] = Math.Max(x0L[dx] + 1, ((dx + 1) * srcW) / dstW);
                xsL[dx] = Math.Max(1, (x1L[dx] - x0L[dx]) / 3);
            }
            int[] y0L = new int[dstH], y1L = new int[dstH], ysL = new int[dstH];
            for (int dy = 0; dy < dstH; dy++) {
                y0L[dy] = (dy * srcH) / dstH; y1L[dy] = Math.Max(y0L[dy] + 1, ((dy + 1) * srcH) / dstH);
                ysL[dy] = Math.Max(1, (y1L[dy] - y0L[dy]) / 3);
            }

            byte[] srcBuf = new byte[absStride * srcH];
            byte[] dstBuf = new byte[dstW * dstH * 3];
            int limit = maxFrames > 0 ? maxFrames : int.MaxValue;
            int frameCount = 0;

            using (var fs = new FileStream(rawRgbPath, FileMode.Create, FileAccess.Write)) {
                while (frameCount < limit) {
                    uint actual, flags; long ts; IMFSample sample;
                    hr = reader.ReadSample(VIDEO, 0, out actual, out flags, out ts, out sample);
                    if (hr != 0 || (flags & 2) != 0) break;
                    // Refresh stride if decoder renegotiates padded macroblock format on first sample.
                    if ((flags & 0x10) != 0) {
                        IMFMediaType cur2;
                        if (reader.GetCurrentMediaType(VIDEO, out cur2) == 0 && cur2 != null) {
                            uint st2 = 0;
                            if (cur2.GetUINT32(ref gStride, out st2) == 0) {
                                int s2 = unchecked((int)st2);
                                bottomUp = s2 < 0;
                                absStride = Math.Max(srcW * 4, Math.Abs(s2));
                                if (srcBuf.Length < absStride * srcH) srcBuf = new byte[absStride * srcH];
                            }
                            Marshal.ReleaseComObject(cur2);
                        }
                    }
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
                                        int rowStride = absStride;
                                        if ((int)curL > rowStride * srcH && (int)curL % srcH == 0) {
                                            rowStride = (int)curL / srcH;
                                            if (srcBuf.Length < rowStride * srcH) srcBuf = new byte[rowStride * srcH];
                                        }
                                        if ((int)curL >= rowStride * srcH) {
                                            Marshal.Copy(ptr, srcBuf, 0, rowStride * srcH);
                                            BoxDownsampleBGRAtoRGB(srcBuf, srcW, srcH, rowStride, bottomUp,
                                                dstBuf, dstW, dstH, x0L, x1L, xsL, y0L, y1L, ysL);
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

    static bool ReadExact(Stream s, byte[] buf, int count) {
        int off = 0;
        while (off < count) {
            int n = s.Read(buf, off, count - off);
            if (n <= 0) return false;
            off += n;
        }
        return true;
    }

    public static void EncodeMp4(string outMp4, int width, int height, int fps, int bitrate, string wavPath) {
        MFStartup(0x00020070, 0);
        IMFSinkWriter writer = null;
        try {
            IMFAttributes swAttr; MFCreateAttributes(out swAttr, 1);
            Guid gVp = MF_SOURCE_READER_ENABLE_VIDEO_PROCESSING;
            swAttr.SetUINT32(ref gVp, 1);
            IntPtr pAttr = Marshal.GetIUnknownForObject(swAttr);
            int hr;
            try { hr = MFCreateSinkWriterFromURL(outMp4, IntPtr.Zero, pAttr, out writer); }
            finally { Marshal.Release(pAttr); }
            if (hr != 0 || writer == null) throw new Exception("MFCreateSinkWriterFromURL failed: 0x" + hr.ToString("X"));

            Guid gMaj = MF_MT_MAJOR_TYPE, gSub = MF_MT_SUBTYPE, gVid = MFMediaType_Video;
            Guid gH264 = MFVideoFormat_H264, gRgb = MFVideoFormat_RGB32;
            Guid gBit = MF_MT_AVG_BITRATE, gInt = MF_MT_INTERLACE_MODE;
            Guid gSz = MF_MT_FRAME_SIZE, gRate = MF_MT_FRAME_RATE, gPar = MF_MT_PIXEL_ASPECT_RATIO;
            Guid gStride = MF_MT_DEFAULT_STRIDE;

            uint W = (uint)width, H = (uint)height, FPS = (uint)Math.Max(1, fps);
            IMFMediaType outV; MFCreateMediaType(out outV);
            outV.SetGUID(ref gMaj, ref gVid); outV.SetGUID(ref gSub, ref gH264);
            outV.SetUINT32(ref gBit, (uint)Math.Max(500000, bitrate));
            outV.SetUINT32(ref gInt, 2);
            outV.SetUINT64(ref gSz, Pack(W, H));
            outV.SetUINT64(ref gRate, Pack(FPS, 1));
            outV.SetUINT64(ref gPar, Pack(1, 1));
            uint vIdx;
            hr = writer.AddStream(outV, out vIdx);
            if (hr != 0) throw new Exception("AddVideoStream failed: 0x" + hr.ToString("X"));

            IMFMediaType inV; MFCreateMediaType(out inV);
            inV.SetGUID(ref gMaj, ref gVid); inV.SetGUID(ref gSub, ref gRgb);
            inV.SetUINT32(ref gInt, 2);
            inV.SetUINT64(ref gSz, Pack(W, H));
            inV.SetUINT64(ref gRate, Pack(FPS, 1));
            inV.SetUINT64(ref gPar, Pack(1, 1));
            // Explicit positive stride guarantees top-down orientation (no inverted MP4 frames).
            inV.SetUINT32(ref gStride, W * 4);
            hr = writer.SetInputMediaType(vIdx, inV, IntPtr.Zero);
            if (hr != 0) throw new Exception("SetVideoInput failed: 0x" + hr.ToString("X"));

            uint aIdx = 0; bool hasA = false;
            byte[] wav = null; uint aCh = 0, aSr = 0, aBps = 16; int dataOff = 0, dataLen = 0;
            if (!string.IsNullOrEmpty(wavPath) && File.Exists(wavPath)) {
                try {
                    wav = File.ReadAllBytes(wavPath);
                    if (wav.Length > 44) {
                        aCh = BitConverter.ToUInt16(wav, 22);
                        aSr = BitConverter.ToUInt32(wav, 24);
                        aBps = BitConverter.ToUInt16(wav, 34);
                        int pos = 12;
                        while (pos + 8 <= wav.Length) {
                            int cLen = BitConverter.ToInt32(wav, pos + 4);
                            if (wav[pos]=='d' && wav[pos+1]=='a' && wav[pos+2]=='t' && wav[pos+3]=='a') {
                                dataOff = pos + 8; dataLen = Math.Min(cLen, wav.Length - dataOff); break;
                            }
                            pos += 8 + cLen + (cLen & 1);
                        }
                        if (dataLen > 0 && (aCh == 1 || aCh == 2) && (aSr == 44100 || aSr == 48000) && aBps == 16) {
                            Guid gAud = MFMediaType_Audio, gAac = MFAudioFormat_AAC, gPcm = MFAudioFormat_PCM;
                            Guid gCh = MF_MT_AUDIO_NUM_CHANNELS, gSr = MF_MT_AUDIO_SAMPLES_PER_SECOND;
                            Guid gBp = MF_MT_AUDIO_BITS_PER_SAMPLE, gAb = MF_MT_AUDIO_AVG_BYTES_PER_SECOND;
                            Guid gBa = MF_MT_AUDIO_BLOCK_ALIGNMENT;
                            IMFMediaType outA; MFCreateMediaType(out outA);
                            outA.SetGUID(ref gMaj, ref gAud); outA.SetGUID(ref gSub, ref gAac);
                            outA.SetUINT32(ref gBp, 16); outA.SetUINT32(ref gCh, aCh);
                            outA.SetUINT32(ref gSr, aSr); outA.SetUINT32(ref gAb, 16000);
                            if (writer.AddStream(outA, out aIdx) == 0) {
                                IMFMediaType inA; MFCreateMediaType(out inA);
                                inA.SetGUID(ref gMaj, ref gAud); inA.SetGUID(ref gSub, ref gPcm);
                                inA.SetUINT32(ref gCh, aCh); inA.SetUINT32(ref gSr, aSr);
                                inA.SetUINT32(ref gBp, aBps);
                                inA.SetUINT32(ref gBa, aCh * (aBps / 8));
                                inA.SetUINT32(ref gAb, aSr * aCh * (aBps / 8));
                                hasA = (writer.SetInputMediaType(aIdx, inA, IntPtr.Zero) == 0);
                            }
                        }
                    }
                } catch { hasA = false; }
            }

            hr = writer.BeginWriting();
            if (hr != 0) throw new Exception("BeginWriting failed: 0x" + hr.ToString("X"));

            long durHns = 10000000L / FPS;
            int rgbLen = width * height * 3;
            int bgraLen = width * height * 4;
            byte[] rgb = new byte[rgbLen];
            byte[] bgra = new byte[bgraLen];
            var stdin = Console.OpenStandardInput();
            long frameIdx = 0;

            while (ReadExact(stdin, rgb, rgbLen)) {
                // RGB -> BGRA top-down conversion
                int si = 0, di = 0;
                while (si < rgbLen) {
                    bgra[di++] = rgb[si + 2];
                    bgra[di++] = rgb[si + 1];
                    bgra[di++] = rgb[si];
                    bgra[di++] = 255;
                    si += 3;
                }
                IMFMediaBuffer buf; MFCreateMemoryBuffer((uint)bgraLen, out buf);
                IntPtr p; uint m, c; buf.Lock(out p, out m, out c);
                Marshal.Copy(bgra, 0, p, bgraLen); buf.Unlock(); buf.SetCurrentLength((uint)bgraLen);
                IMFSample smp; MFCreateSample(out smp); smp.AddBuffer(buf);
                smp.SetSampleTime(frameIdx * durHns); smp.SetSampleDuration(durHns);
                hr = writer.WriteSample(vIdx, smp);
                Marshal.ReleaseComObject(smp); Marshal.ReleaseComObject(buf);
                if (hr != 0) throw new Exception("WriteSample(video) failed: 0x" + hr.ToString("X"));
                frameIdx++;
            }

            if (hasA && wav != null && dataLen > 0 && frameIdx > 0) {
                double totalSec = (double)frameIdx / FPS;
                int blockAlign = (int)(aCh * (aBps / 8));
                int bytesPerSec = (int)(aSr * blockAlign);
                int maxBytes = Math.Min(dataLen, (int)(bytesPerSec * totalSec));
                int chunk = Math.Max(blockAlign, (bytesPerSec / 10) - ((bytesPerSec / 10) % blockAlign));
                int off = 0; long ts = 0;
                while (off < maxBytes) {
                    int n = Math.Min(chunk, maxBytes - off);
                    n -= n % blockAlign;
                    if (n <= 0) break;
                    long d = (long)n * 10000000L / bytesPerSec;
                    IMFMediaBuffer buf; MFCreateMemoryBuffer((uint)n, out buf);
                    IntPtr p; uint m, c; buf.Lock(out p, out m, out c);
                    Marshal.Copy(wav, dataOff + off, p, n); buf.Unlock(); buf.SetCurrentLength((uint)n);
                    IMFSample smp; MFCreateSample(out smp); smp.AddBuffer(buf);
                    smp.SetSampleTime(ts); smp.SetSampleDuration(d);
                    writer.WriteSample(aIdx, smp);
                    Marshal.ReleaseComObject(smp); Marshal.ReleaseComObject(buf);
                    off += n; ts += d;
                }
            }

            hr = writer.Finalize();
            if (hr != 0) throw new Exception("SinkWriter.Finalize failed: 0x" + hr.ToString("X"));
        } finally {
            if (writer != null) Marshal.ReleaseComObject(writer);
            MFShutdown();
        }
    }

    public static string ListWebcams() {
        MFStartup(0x00020070, 0);
        try {
            IMFAttributes attr; MFCreateAttributes(out attr, 1);
            Guid gT = MF_DEVSOURCE_ATTRIBUTE_SOURCE_TYPE, gV = MF_DEVSOURCE_ATTRIBUTE_SOURCE_TYPE_VIDCAP_GUID;
            attr.SetGUID(ref gT, ref gV);
            IntPtr ppAct; uint cnt = 0;
            if (MFEnumDeviceSources(attr, out ppAct, out cnt) != 0 || cnt == 0) return "[]";
            var names = new System.Collections.Generic.List<string>();
            Guid gName = MF_DEVSOURCE_ATTRIBUTE_FRIENDLY_NAME;
            for (int i = 0; i < cnt; i++) {
                IntPtr pItem = Marshal.ReadIntPtr(ppAct, i * IntPtr.Size);
                var act = (IMFActivate)Marshal.GetObjectForIUnknown(pItem);
                IntPtr pStr; uint len;
                string nm = "Camera " + i;
                if (act.GetAllocatedString(ref gName, out pStr, out len) == 0 && pStr != IntPtr.Zero) {
                    nm = Marshal.PtrToStringUni(pStr) ?? nm;
                    Marshal.FreeCoTaskMem(pStr);
                }
                names.Add("\"" + nm.Replace("\\", "\\\\").Replace("\"", "\\\"") + "\"");
                Marshal.ReleaseComObject(act);
                Marshal.Release(pItem);
            }
            Marshal.FreeCoTaskMem(ppAct);
            return "[" + string.Join(",", names) + "]";
        } finally { MFShutdown(); }
    }

    public static void StreamWebcam(int deviceIdx, int maxDim, int maxFrames) {
        MFStartup(0x00020070, 0);
        IMFSourceReader reader = null;
        IMFActivate chosen = null;
        IntPtr pSrc = IntPtr.Zero;
        try {
            IMFAttributes attr; MFCreateAttributes(out attr, 1);
            Guid gT = MF_DEVSOURCE_ATTRIBUTE_SOURCE_TYPE, gV = MF_DEVSOURCE_ATTRIBUTE_SOURCE_TYPE_VIDCAP_GUID;
            attr.SetGUID(ref gT, ref gV);
            IntPtr ppAct; uint cnt = 0;
            int hr = MFEnumDeviceSources(attr, out ppAct, out cnt);
            if (hr != 0 || cnt == 0) throw new Exception("No webcam found");
            int idx = Math.Max(0, Math.Min((int)cnt - 1, deviceIdx));
            for (int i = 0; i < cnt; i++) {
                IntPtr pItem = Marshal.ReadIntPtr(ppAct, i * IntPtr.Size);
                if (i == idx) chosen = (IMFActivate)Marshal.GetObjectForIUnknown(pItem);
                Marshal.Release(pItem);
            }
            Marshal.FreeCoTaskMem(ppAct);

            Guid iidSrc = IID_IMFMediaSource;
            hr = chosen.ActivateObject(ref iidSrc, out pSrc);
            if (hr != 0 || pSrc == IntPtr.Zero) throw new Exception("ActivateObject(Camera) failed: 0x" + hr.ToString("X"));

            IMFAttributes rAttr; MFCreateAttributes(out rAttr, 1);
            Guid gVp = MF_SOURCE_READER_ENABLE_VIDEO_PROCESSING;
            rAttr.SetUINT32(ref gVp, 1);
            IntPtr pRAttr = Marshal.GetIUnknownForObject(rAttr);
            try { hr = MFCreateSourceReaderFromMediaSource(pSrc, pRAttr, out reader); }
            finally { Marshal.Release(pRAttr); }
            if (hr != 0 || reader == null) throw new Exception("CreateSourceReader(Camera) failed: 0x" + hr.ToString("X"));

            uint VIDEO = 0xFFFFFFFC;
            IMFMediaType pType; MFCreateMediaType(out pType);
            Guid gMaj = MF_MT_MAJOR_TYPE, gVid = MFMediaType_Video, gSub = MF_MT_SUBTYPE, gRgb = MFVideoFormat_RGB32;
            pType.SetGUID(ref gMaj, ref gVid); pType.SetGUID(ref gSub, ref gRgb);
            hr = reader.SetCurrentMediaType(VIDEO, IntPtr.Zero, pType);
            if (hr != 0) throw new Exception("Camera SetCurrentMediaType(RGB32) failed: 0x" + hr.ToString("X"));

            IMFMediaType cur; reader.GetCurrentMediaType(VIDEO, out cur);
            Guid gSize = MF_MT_FRAME_SIZE, gStride = MF_MT_DEFAULT_STRIDE;
            ulong fsize = 0; uint strideU = 0;
            cur.GetUINT64(ref gSize, out fsize);
            int hasStride = cur.GetUINT32(ref gStride, out strideU);
            int srcW = (int)(fsize >> 32), srcH = (int)(fsize & 0xFFFFFFFF);
            int stride = (hasStride == 0) ? unchecked((int)strideU) : srcW * 4;
            bool bottomUp = stride < 0;
            int absStride = Math.Max(srcW * 4, Math.Abs(stride));

            double scale = Math.Min(1.0, (double)maxDim / Math.Max(srcW, srcH));
            int dstW = Math.Max(16, (int)Math.Round(srcW * scale));
            int dstH = Math.Max(16, (int)Math.Round(srcH * scale));

            int[] x0L = new int[dstW], x1L = new int[dstW], xsL = new int[dstW];
            for (int dx = 0; dx < dstW; dx++) {
                x0L[dx] = (dx * srcW) / dstW; x1L[dx] = Math.Max(x0L[dx] + 1, ((dx + 1) * srcW) / dstW);
                xsL[dx] = Math.Max(1, (x1L[dx] - x0L[dx]) / 3);
            }
            int[] y0L = new int[dstH], y1L = new int[dstH], ysL = new int[dstH];
            for (int dy = 0; dy < dstH; dy++) {
                y0L[dy] = (dy * srcH) / dstH; y1L[dy] = Math.Max(y0L[dy] + 1, ((dy + 1) * srcH) / dstH);
                ysL[dy] = Math.Max(1, (y1L[dy] - y0L[dy]) / 3);
            }

            // Write 8-byte binary header (dstW, dstH) then continuous raw RGB frames to stdout.
            var stdout = Console.OpenStandardOutput();
            byte[] hdr = new byte[8];
            Buffer.BlockCopy(BitConverter.GetBytes(dstW), 0, hdr, 0, 4);
            Buffer.BlockCopy(BitConverter.GetBytes(dstH), 0, hdr, 4, 4);
            stdout.Write(hdr, 0, 8); stdout.Flush();

            byte[] srcBuf = new byte[absStride * srcH];
            byte[] dstBuf = new byte[dstW * dstH * 3];
            int count = 0;
            int lim = maxFrames > 0 ? maxFrames : int.MaxValue;
            while (count < lim) {
                uint actual, flags; long ts; IMFSample sample;
                hr = reader.ReadSample(VIDEO, 0, out actual, out flags, out ts, out sample);
                if (hr != 0 || (flags & 2) != 0) break;
                if (sample == null) continue;
                try {
                    IMFMediaBuffer buf;
                    if (sample.ConvertToContiguousBuffer(out buf) == 0 && buf != null) {
                        try {
                            IntPtr ptr; uint maxL, curL;
                            if (buf.Lock(out ptr, out maxL, out curL) == 0) {
                                try {
                                    if ((int)curL >= absStride * srcH) {
                                        Marshal.Copy(ptr, srcBuf, 0, absStride * srcH);
                                        BoxDownsampleBGRAtoRGB(srcBuf, srcW, srcH, absStride, bottomUp,
                                            dstBuf, dstW, dstH, x0L, x1L, xsL, y0L, y1L, ysL);
                                        stdout.Write(dstBuf, 0, dstBuf.Length);
                                        stdout.Flush();
                                        count++;
                                    }
                                } finally { buf.Unlock(); }
                            }
                        } finally { Marshal.ReleaseComObject(buf); }
                    }
                } finally { Marshal.ReleaseComObject(sample); }
            }
        } catch {
            // Broken pipe on parent stop exits cleanly.
        } finally {
            if (reader != null) Marshal.ReleaseComObject(reader);
            if (pSrc != IntPtr.Zero) Marshal.Release(pSrc);
            if (chosen != null) { try { chosen.ShutdownObject(); } catch {} Marshal.ReleaseComObject(chosen); }
            MFShutdown();
        }
    }
}
"""


def _ps_q(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


_MF_DLL_PATH = os.path.join(
    tempfile.gettempdir(),
    f"pixascii_mf_{hashlib.sha256(_MF_CSHARP.encode('utf-8')).hexdigest()[:12]}.dll",
)


def _write_mf_runner(tmp_dir: str, body: str) -> str:
    """Create lightweight PS runner that reuses the SHA-256 cached MfEngine.dll across calls."""
    ps_path = os.path.join(tmp_dir, "run.ps1")
    cs_path = os.path.join(tmp_dir, "mf_engine.cs")
    with open(cs_path, "w", encoding="utf-8") as f:
        f.write(_MF_CSHARP)
    ps_script = (
        "$ErrorActionPreference = 'Stop'\n"
        f"$dll = {_ps_q(_MF_DLL_PATH)}\n"
        "if (-not (Test-Path -LiteralPath $dll)) {\n"
        f"    $code = Get-Content -Raw -LiteralPath {_ps_q(cs_path)}\n"
        "    $tmpDll = Join-Path ([System.IO.Path]::GetDirectoryName($dll)) (([System.IO.Path]::GetFileNameWithoutExtension($dll)) + '.' + $PID + '.tmp.dll')\n"
        "    Add-Type -TypeDefinition $code -OutputAssembly $tmpDll\n"
        "    try { Move-Item -LiteralPath $tmpDll -Destination $dll -Force } catch { if (Test-Path -LiteralPath $tmpDll) { Remove-Item -LiteralPath $tmpDll -Force -ErrorAction SilentlyContinue } }\n"
        "}\n"
        "Add-Type -Path $dll\n"
        f"{body}\n"
    )
    with open(ps_path, "w", encoding="utf-8") as f:
        f.write(ps_script)
    return ps_path


@dataclass
class MediaClip:
    frames: np.ndarray  # (N, H, W, 3) uint8 RGB (ndarray or read-only np.memmap for long videos)
    fps: float
    duration: float
    is_still: bool
    source_path: str
    audio_path: str | None = None
    audio_env: np.ndarray | None = None  # 30Hz normalized 0..1 audio beat/RMS envelope
    src_size: tuple[int, int] = (0, 0)
    rot_k: int = 0
    _temp_dir: str | None = None
    _webcam: object | None = None

    @property
    def is_live(self) -> bool:
        return self._webcam is not None

    @property
    def height(self) -> int:
        if self._webcam is not None:
            return int(self._webcam.latest().shape[0])
        return int(self.frames.shape[2] if (self.rot_k % 2) else self.frames.shape[1])

    @property
    def width(self) -> int:
        if self._webcam is not None:
            return int(self._webcam.latest().shape[1])
        return int(self.frames.shape[1] if (self.rot_k % 2) else self.frames.shape[2])

    @property
    def count(self) -> int:
        return 1 if self._webcam is not None else int(self.frames.shape[0])

    def frame_at(self, t: float) -> np.ndarray:
        if self._webcam is not None:
            return self._webcam.latest()
        if self.count <= 1:
            fr = self.frames[0]
        else:
            idx = int((t % max(self.duration, 1e-3)) * self.fps) % self.count
            fr = self.frames[idx]
        if self.rot_k:
            return np.ascontiguousarray(np.rot90(fr, k=self.rot_k))
        # Always detach from disk-backed memmap so caller frames remain valid after clip.close().
        return np.array(fr, dtype=np.uint8, copy=True)

    def energy_at(self, t: float) -> float:
        if self.audio_env is None or len(self.audio_env) == 0:
            return 0.0
        pos = (t % max(self.duration, 1e-3)) / max(self.duration, 1e-3)
        idx = min(len(self.audio_env) - 1, max(0, int(pos * len(self.audio_env))))
        return float(self.audio_env[idx])

    def close(self):
        if self._webcam is not None:
            try:
                self._webcam.close()
            except Exception:
                pass
            self._webcam = None
        # Release any np.memmap file handle before removing temp directory on Windows.
        mm = getattr(self.frames, "_mmap", None)
        if mm is not None:
            try:
                mm.close()
            except Exception:
                pass
        self.frames = np.zeros((1, 16, 16, 3), dtype=np.uint8)
        if self._temp_dir and os.path.isdir(self._temp_dir):
            shutil.rmtree(self._temp_dir, ignore_errors=True)
            if self._temp_dir in _TEMP_DIRS:
                _TEMP_DIRS.remove(self._temp_dir)
            self._temp_dir = None


def _fit_size(w: int, h: int, max_dim: int) -> tuple[int, int]:
    scale = min(1.0, max_dim / max(w, h, 1))
    return max(16, int(round(w * scale))), max(16, int(round(h * scale)))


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
        if norm.size >= 3:
            norm = np.convolve(np.pad(norm, 1, mode="edge"), [0.25, 0.5, 0.25], mode="valid")
        return norm.astype(np.float32)
    except Exception:
        return None


def load_image(path: str, max_dim: int = 540, max_frames: int = 480) -> MediaClip:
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

        frames, durations = [], []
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


def _load_video_ffmpeg(abs_path: str, tmp_dir: str, max_dim: int, max_frames: int, target_fps: float) -> MediaClip:
    """Cross-platform ffmpeg/ffprobe video decoder fallback for macOS/Linux (or Windows with ffmpeg)."""
    ff, fp = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if not ff or not fp:
        raise RuntimeError("Video decode requires Windows Media Foundation (Windows) or ffmpeg/ffprobe on PATH.")

    probe = subprocess.run(
        [fp, "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=width,height,r_frame_rate", "-of", "json", abs_path],
        capture_output=True, text=True, check=True,
    )
    info = json.loads(probe.stdout)["streams"][0]
    src_w, src_h = int(info["width"]), int(info["height"])
    num, _, den = info.get("r_frame_rate", "30/1").partition("/")
    src_fps = float(num) / max(1.0, float(den or 1.0))
    fps = min(src_fps, target_fps if target_fps > 0 else src_fps)
    dst_w, dst_h = _fit_size(src_w, src_h, max_dim)

    raw_path = os.path.join(tmp_dir, "frames.rgb")
    wav_path = os.path.join(tmp_dir, "audio.wav")
    vcmd = [ff, "-v", "error", "-i", abs_path, "-vf", f"fps={fps:.4f},scale={dst_w}:{dst_h}", "-f", "rawvideo", "-pix_fmt", "rgb24"]
    if max_frames > 0:
        vcmd += ["-frames:v", str(max_frames)]
    vcmd.append(raw_path)
    subprocess.run(vcmd, check=True)

    fsize = os.path.getsize(raw_path)
    n = fsize // (dst_w * dst_h * 3)
    if n <= 0:
        raise RuntimeError("No decodable frames produced by ffmpeg.")
    mm = np.memmap(raw_path, dtype=np.uint8, mode="r", shape=(n, dst_h, dst_w, 3))

    dur = n / max(fps, 1.0)
    acmd = [ff, "-v", "error", "-i", abs_path, "-t", f"{dur + 0.25:.3f}", "-vn", "-acodec", "pcm_s16le", "-ar", "44100", "-ac", "2", wav_path]
    res_a = subprocess.run(acmd, capture_output=True)
    audio_path = wav_path if (res_a.returncode == 0 and os.path.exists(wav_path) and os.path.getsize(wav_path) > 44) else None
    return MediaClip(
        frames=mm, fps=fps, duration=dur, is_still=False, source_path=abs_path,
        audio_path=audio_path, audio_env=_compute_audio_envelope(audio_path),
        src_size=(src_w, src_h), _temp_dir=tmp_dir,
    )


def load_video(path: str, max_dim: int = 480, max_frames: int = 5400, target_fps: float = 30.0) -> MediaClip:
    """Decode video frames into disk-backed memmap (near-zero RAM even for long clips) + PCM WAV audio."""
    abs_path = os.path.abspath(path)
    tmp_dir = tempfile.mkdtemp(prefix="pixascii_")
    _TEMP_DIRS.append(tmp_dir)

    if not IS_WIN:
        try:
            return _load_video_ffmpeg(abs_path, tmp_dir, max_dim, max_frames, target_fps)
        except Exception:
            shutil.rmtree(tmp_dir, ignore_errors=True)
            raise

    raw_path = os.path.join(tmp_dir, "frames.rgb")
    wav_path = os.path.join(tmp_dir, "audio.wav")
    ps_path = _write_mf_runner(
        tmp_dir,
        f"$res = [MfEngine]::Extract({_ps_q(abs_path)}, {_ps_q(raw_path)}, {_ps_q(wav_path)}, {int(max_dim)}, {int(max_frames)}, {float(target_fps)})\n"
        "Write-Output $res",
    )

    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps_path],
        capture_output=True, text=True, creationflags=flags, timeout=600,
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

    avail = os.path.getsize(raw_path) // (h * w * 3)
    n = min(n, avail)
    # Disk-backed read-only memmap keeps RAM flat even for multi-minute videos while preserving O(1) scrubbing.
    mm = np.memmap(raw_path, dtype=np.uint8, mode="r", shape=(n, h, w, 3))

    rot = int(meta.get("rot", 0)) % 360
    rot_k = -(rot // 90) if rot in (90, 180, 270) else 0
    audio_path = wav_path if meta.get("has_audio") and os.path.exists(wav_path) else None
    fps = float(meta["fps"]) if meta.get("fps", 0) > 0.5 else 30.0
    dur = float(meta["dur"]) if meta.get("dur", 0) > 0.05 else n / fps
    return MediaClip(
        frames=mm,
        fps=fps,
        duration=dur,
        is_still=False,
        source_path=abs_path,
        audio_path=audio_path,
        audio_env=_compute_audio_envelope(audio_path),
        src_size=(int(meta["src_w"]), int(meta["src_h"])),
        rot_k=rot_k,
        _temp_dir=tmp_dir,
    )


def load_media(path: str, max_dim: int = 480, max_frames: int = 5400, target_fps: float = 30.0) -> MediaClip:
    """Auto-detect image vs video and load into a MediaClip."""
    if not os.path.isfile(path):
        raise FileNotFoundError(f"File not found: {path}")
    ext = os.path.splitext(path)[1].lower()
    if ext in IMAGE_EXTS:
        return load_image(path, max_dim=max(540, max_dim), max_frames=min(600, max_frames) if max_frames > 0 else 600)
    if ext in VIDEO_EXTS:
        return load_video(path, max_dim=max_dim, max_frames=max_frames, target_fps=target_fps)
    try:
        return load_image(path, max_dim=max(540, max_dim), max_frames=600)
    except Exception:
        return load_video(path, max_dim=max_dim, max_frames=max_frames, target_fps=target_fps)


class MP4Writer:
    """Streaming H.264 + AAC MP4 writer via native Windows IMFSinkWriter (or ffmpeg fallback)."""

    def __init__(self, out_path: str, width: int, height: int, fps: int = 24,
                 audio_wav: str | None = None, bitrate: int | None = None):
        # 16-pixel H.264 macroblock alignment prevents Media Foundation stride padding shear across all players.
        self.width = max(16, ((int(width) + 8) // 16) * 16)
        self.height = max(16, ((int(height) + 8) // 16) * 16)
        self.fps = max(1, int(round(fps)))
        if bitrate is None:
            bitrate = max(2_500_000, min(14_000_000, int(self.width * self.height * self.fps * 0.28)))
        self.out_path = os.path.abspath(out_path)
        self.tmp_dir = tempfile.mkdtemp(prefix="pixmp4_")
        _TEMP_DIRS.append(self.tmp_dir)
        self.count = 0

        if IS_WIN:
            wav_arg = os.path.abspath(audio_wav) if (audio_wav and os.path.exists(audio_wav)) else ""
            ps_path = _write_mf_runner(
                self.tmp_dir,
                f"[MfEngine]::EncodeMp4({_ps_q(self.out_path)}, {self.width}, {self.height}, {self.fps}, {int(bitrate)}, {_ps_q(wav_arg)})",
            )
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            self._proc = subprocess.Popen(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps_path],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                creationflags=flags,
            )
        else:
            ff = shutil.which("ffmpeg")
            if not ff:
                raise RuntimeError("MP4 export requires Windows Media Foundation (Windows) or ffmpeg on PATH.")
            cmd = [ff, "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                   "-s", f"{self.width}x{self.height}", "-r", str(self.fps), "-i", "-"]
            if audio_wav and os.path.exists(audio_wav):
                cmd += ["-i", audio_wav, "-shortest", "-c:a", "aac", "-b:a", "128k"]
            cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", self.out_path]
            self._proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def write(self, img_or_rgb):
        if isinstance(img_or_rgb, Image.Image):
            im = img_or_rgb.convert("RGB")
            if im.size != (self.width, self.height):
                im = im.resize((self.width, self.height), Image.Resampling.LANCZOS)
            raw = im.tobytes()
        else:
            arr = np.asarray(img_or_rgb, dtype=np.uint8)
            if arr.shape[1] != self.width or arr.shape[0] != self.height:
                arr = np.asarray(Image.fromarray(arr, "RGB").resize((self.width, self.height), Image.Resampling.LANCZOS), dtype=np.uint8)
            raw = arr.tobytes()
        self._proc.stdin.write(raw)
        self.count += 1

    def close(self):
        try:
            if self._proc.stdin:
                self._proc.stdin.close()
            out, err = self._proc.communicate(timeout=180)
            if self._proc.returncode != 0:
                raise RuntimeError(f"MP4 encode failed: {(err or out).decode('utf-8', 'replace').strip()}")
        finally:
            shutil.rmtree(self.tmp_dir, ignore_errors=True)
            if self.tmp_dir in _TEMP_DIRS:
                _TEMP_DIRS.remove(self.tmp_dir)


def list_webcams() -> list[str]:
    """List available Windows video capture devices."""
    if not IS_WIN:
        return []
    tmp_dir = tempfile.mkdtemp(prefix="pixcam_")
    try:
        ps_path = _write_mf_runner(tmp_dir, "Write-Output ([MfEngine]::ListWebcams())")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps_path],
            capture_output=True, text=True, creationflags=flags, timeout=20,
        )
        lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip().startswith("[")]
        return json.loads(lines[-1]) if lines else []
    except Exception:
        return []
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


class WebcamStream:
    """Real-time background Windows Media Foundation webcam RGB frame stream (zero OpenCV)."""

    def __init__(self, device_index: int = 0, max_dim: int = 240, mirror: bool = True):
        if not IS_WIN:
            raise RuntimeError("Native webcam capture is supported on Windows Media Foundation.")
        self.mirror = mirror
        self._lock = threading.Lock()
        self._stop = False
        self._frame = np.zeros((180, 240, 3), dtype=np.uint8)
        self._ready = threading.Event()
        self._err = None
        self.tmp_dir = tempfile.mkdtemp(prefix="pixwcam_")
        _TEMP_DIRS.append(self.tmp_dir)

        ps_path = _write_mf_runner(self.tmp_dir, f"[MfEngine]::StreamWebcam({int(device_index)}, {int(max_dim)}, 0)")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self._proc = subprocess.Popen(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps_path],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=flags,
        )
        self._thread = threading.Thread(target=self._reader_loop, daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout=12.0):
            self.close()
            raise RuntimeError(self._err or "Webcam startup timed out (camera may be busy or unavailable).")
        if self._err:
            self.close()
            raise RuntimeError(self._err)

    def _read_exact(self, n: int) -> bytes | None:
        buf = bytearray()
        while len(buf) < n and not self._stop:
            chunk = self._proc.stdout.read(n - len(buf))
            if not chunk:
                return None
            buf.extend(chunk)
        return bytes(buf) if len(buf) == n else None

    def _reader_loop(self):
        try:
            hdr = self._read_exact(8)
            if not hdr:
                err_txt = self._proc.stderr.read().decode("utf-8", "replace").strip() if self._proc.stderr else ""
                self._err = err_txt or "Could not open webcam stream."
                self._ready.set()
                return
            w = int.from_bytes(hdr[:4], "little")
            h = int.from_bytes(hdr[4:8], "little")
            if w < 16 or h < 16 or w > 4096 or h > 4096:
                self._err = f"Invalid webcam header ({w}x{h})."
                self._ready.set()
                return
            nbytes = w * h * 3
            while not self._stop:
                raw = self._read_exact(nbytes)
                if not raw:
                    break
                arr = np.frombuffer(raw, dtype=np.uint8).reshape((h, w, 3))
                if self.mirror:
                    arr = np.ascontiguousarray(arr[:, ::-1, :])
                with self._lock:
                    self._frame = arr
                if not self._ready.is_set():
                    self._ready.set()
        except Exception as exc:
            self._err = str(exc)
            self._ready.set()

    def latest(self) -> np.ndarray:
        with self._lock:
            return self._frame

    def close(self):
        self._stop = True
        try:
            self._proc.terminate()
            self._proc.wait(timeout=2.0)
        except Exception:
            try:
                self._proc.kill()
            except Exception:
                pass
        shutil.rmtree(self.tmp_dir, ignore_errors=True)
        if self.tmp_dir in _TEMP_DIRS:
            _TEMP_DIRS.remove(self.tmp_dir)


def open_webcam_clip(device_index: int = 0, max_dim: int = 360) -> MediaClip:
    """Wrap live WebcamStream in a standard MediaClip for zero-friction Studio playback."""
    cam = WebcamStream(device_index=device_index, max_dim=max_dim, mirror=True)
    fr = cam.latest()
    return MediaClip(
        frames=fr[None, ...],
        fps=30.0,
        duration=10.0,
        is_still=False,
        source_path=f"Webcam #{device_index}",
        src_size=(fr.shape[1], fr.shape[0]),
        _webcam=cam,
    )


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
            self._winmm = ctypes.windll.winmm if IS_WIN else None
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
        if winsound is not None:
            try:
                winsound.PlaySound(self.wav_path, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_LOOP)
                self.mode = "winsound"
                self.muted = False
                self.paused = False
                return
            except Exception:
                pass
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
        elif self.mode == "winsound" and winsound is not None:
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
        elif self.mode == "winsound" and winsound is not None:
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
