"""Normalize reviewed sprite rectangles in native wrap order."""

def rectangles(sprites,w,h):
    if len(sprites)<=1: return [(0,0,w,h)]
    out=[]
    for _,x,y,rw,rh in sprites:
        if any(v!=int(v) or v<0 for v in (x,y,rw,rh)): raise ValueError('fractional/negative raster rectangle')
        x,y,rw,rh=map(int,(x,y,rw,rh))
        if not rw or not rh: continue
        x%=w;y%=h;rw=min(rw,w);rh=min(rh,h)
        right,bottom=max(0,x+rw-w),max(0,y+rh-h)
        if right and bottom: out.append((0,0,right,bottom))
        if right: out.append((0,y,right,min(rh,h-y)))
        if bottom: out.append((x,0,min(rw,w-x),bottom))
        out.append((x,y,min(rw,w-x),min(rh,h-y)))
    return out
