"""Bounded image headers shared by reviewed content compilers.

Callers still own exact resource guards and allowed native formats. These
checks do not decode images or authorize a game's runtime decoder.
"""
import struct
import zlib


def _png_size(data,color_type):
    if not 8 <= len(data) <= 16*1024*1024 or data[:8] != b'\x89PNG\r\n\x1a\n':
        raise ValueError('bounded PNG signature')
    at=8;chunks=[]
    while at+12 <= len(data):
        size=struct.unpack_from('>I',data,at)[0];end=at+size+12
        if end>len(data) or zlib.crc32(data[at+4:end-4])!=struct.unpack_from('>I',data,end-4)[0]:
            raise ValueError('PNG chunk/CRC')
        chunks.append((data[at+4:at+8],data[at+8:end-4]));at=end
    if (at!=len(data) or not chunks or chunks[0][0]!=b'IHDR' or len(chunks[0][1])!=13 or
            chunks[-1]!=(b'IEND',b'') or not any(kind==b'IDAT' for kind,_ in chunks)):
        raise ValueError('PNG structure')
    width,height,*flags=struct.unpack('>2I5B',chunks[0][1])
    if not 0<width<=4096 or not 0<height<=4096 or flags!=[8,color_type,0,0,0]:
        raise ValueError('bounded noninterlaced PNG mode required')
    return width,height


def rgba_png_size(data):
    return _png_size(data,6)


def rgb_png_size(data):
    return _png_size(data,2)


def baseline_vga_jpeg_size(data):
    return baseline_jpeg_size(data, (640, 480))


def baseline_jpeg_size(data, expected_size):
    if not 4 <= len(data) <= 16*1024*1024 or data[:2]!=b'\xff\xd8' or data[-2:]!=b'\xff\xd9':
        raise ValueError('bounded JPEG signature')
    at=2;frame=None
    while at+4<=len(data):
        if data[at]!=255:raise ValueError('JPEG marker boundary')
        while at<len(data) and data[at]==255:at+=1
        if at+3>len(data):break
        marker=data[at];length=int.from_bytes(data[at+1:at+3],'big')
        if length<2 or at+1+length>len(data):raise ValueError('JPEG segment boundary')
        if marker==0xC0:
            if frame or length!=17 or data[at+3]!=8 or data[at+8]!=3:
                raise ValueError('baseline RGB JPEG required')
            frame=(int.from_bytes(data[at+6:at+8],'big'),int.from_bytes(data[at+4:at+6],'big'))
        elif 0xC1<=marker<0xD0 and marker not in (0xC4,0xC8,0xCC):
            raise ValueError('unsupported JPEG frame')
        if marker==0xDA:
            if frame!=expected_size or length!=12:raise ValueError('JPEG canvas/scan')
            return frame
        at+=1+length
    raise ValueError('JPEG missing scan')
