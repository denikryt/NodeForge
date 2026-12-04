"""Numerical surface checks for evaluated Blender meshes (test-only code).

BVH candidate pairs and an independent AABB sweep are checked in double precision. Coplanar positive-area
intersection and transverse crossing beyond a shared mesh edge are reported
separately from ordinary topological contact. This is a regression detector,
not a proof of global solid validity.
"""
import math
import numpy as np
from mathutils.bvhtree import BVHTree


def sub(a, b):
    return tuple(x-y for x,y in zip(a,b))


def dot(a,b):
    return sum(x*y for x,y in zip(a,b))


def cross(a,b):
    return (a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0])


def length(a):
    return math.sqrt(dot(a,a))


def normal(t):
    return cross(sub(t[1],t[0]),sub(t[2],t[0]))


def cross2(a,b):
    return a[0]*b[1]-a[1]*b[0]


def polygon_area(poly):
    if len(poly)<3:
        return 0.
    o=poly[0]
    return abs(sum(cross2(sub(poly[i],o),sub(poly[i+1],o)) for i in range(1,len(poly)-1)))*.5


def coplanar_area(a,b,n):
    """Project to dominant normal axis and clip convex triangles."""
    k=max(range(3),key=lambda j:abs(n[j])); axes=[j for j in range(3) if j!=k]
    o=a[0]
    def project(p):return tuple(p[j]-o[j] for j in axes)
    poly=[project(p) for p in a]; clip=[project(p) for p in b]
    if cross2(sub(clip[1],clip[0]),sub(clip[2],clip[0]))<0:clip.reverse()
    for c,d in zip(clip,clip[1:]+clip[:1]):
        if not poly:break
        edge=sub(d,c)
        def dist(p):return cross2(edge,sub(p,c))
        out=[]
        for p,q in zip(poly,poly[1:]+poly[:1]):
            dp,dq=dist(p),dist(q)
            if dp>=0:out.append(p)
            if (dp>=0)!=(dq>=0):
                t=dp/(dp-dq);out.append(tuple(x+t*(y-x) for x,y in zip(p,q)))
        poly=out
    return polygon_area(poly)/abs(n[k])


def plane_interval(t,dist,direction,origin,eps):
    pts=[]
    for p,q,a,b in zip(t,t[1:]+t[:1],dist,dist[1:]+dist[:1]):
        if abs(a)<=eps:pts.append(p)
        if (a<-eps and b>eps) or (a>eps and b<-eps):
            v=a/(a-b);pts.append(tuple(x+v*(y-x) for x,y in zip(p,q)))
    if not pts:return None
    proj=[dot(sub(p,origin),direction) for p in pts]
    return min(proj),max(proj)


def coplanar_pairs(ts, unit, lengths, eps):
    """AABB sweep + vectorized separating-axis rejection of coplanar pairs."""
    t=np.asarray(ts,dtype=np.float64)
    normals=np.asarray(unit,dtype=np.float64)
    lo=t.min(axis=1); hi=t.max(axis=1)
    axis=int(np.argmax(np.ptp(lo,axis=0)))
    order=np.argsort(lo[:,axis],kind='stable')
    lo=lo[order]; hi=hi[order]; n=normals[order]
    ends=np.searchsorted(lo[:,axis],hi[:,axis]+eps,side='right')
    rest=[j for j in range(3) if j!=axis]
    # In the plane of each triangle, its three edge normals define the
    # separating axes. Reject mere boundary contact before polygon clipping.
    axes=np.cross(np.roll(t,-1,axis=1)-t,normals[:,None,:])
    norms=np.linalg.norm(axes,axis=2)
    axes=axes/np.maximum(norms[:,:,None],1e-300)
    proj=np.einsum('ijk,ilk->ijl',t,axes)
    pmin,pmax=proj.min(axis=1),proj.max(axis=1)
    for pos,end in enumerate(ends):
        start=pos+1
        if start>=end or lengths[int(order[pos])]==0:continue
        keep=np.ones(end-start,dtype=bool)
        for j in rest:
            keep&=(lo[start:end,j]<=hi[pos,j]+eps)&(hi[start:end,j]>=lo[pos,j]-eps)
        idx=np.flatnonzero(keep)+start
        if not len(idx):continue
        idx=idx[np.abs(np.einsum('ij,j->i',n[idx],n[pos]))>=1.-5e-9]
        if not len(idx):continue
        i=int(order[pos]); js=order[idx]
        distances=np.abs(np.einsum('ijk,k->ij',t[js]-t[i,0],normals[i]))
        js=js[np.max(distances,axis=1)<=eps]
        if not len(js):continue
        distances=np.abs(np.einsum('ijk,ik->ij',t[i][None,:,:]-t[js,0,None,:],normals[js]))
        js=js[np.max(distances,axis=1)<=eps]
        if not len(js):continue
        other=np.einsum('ijk,lk->ijl',t[js],axes[i])
        overlap=np.minimum(other.max(axis=1),pmax[i])-np.maximum(other.min(axis=1),pmin[i])
        js=js[np.min(overlap,axis=1)>eps*.5]
        if not len(js):continue
        other=np.einsum('jk,ilk->ijl',t[i],axes[js])
        overlap=np.minimum(other.max(axis=1),pmax[js])-np.maximum(other.min(axis=1),pmin[js])
        for j in js[np.min(overlap,axis=1)>eps*.5]:
            if lengths[int(j)]>0: yield i,int(j)


def surface_audit(mesh):
    mesh.calc_loop_triangles()
    coords=[tuple(v.co) for v in mesh.vertices]
    if not coords:
        return dict(nonfinite_vertices=0,degenerate_triangles=0,zero_edges=0,
                    bvh_nonadjacent=0,coplanar_overlaps=0,crossings=0,
                    max_overlap_area=0.,max_crossing_length=0.,max_radius_xy=0.)
    finite=all(math.isfinite(c) for p in coords for c in p)
    assert finite,'nonfinite coordinates'
    tris=[tuple(t.vertices) for t in mesh.loop_triangles]
    ext=[max(p[j] for p in coords)-min(p[j] for p in coords) for j in range(3)]
    size=max(ext); mag=max(abs(c) for p in coords for c in p)
    # Blender coordinates are float32. Local scale plus coordinate magnitude
    # distinguishes sub-ULP contacts from meaningful surface intersections.
    eps=max(size*1e-7,mag*2e-7,1e-12)
    ts=[tuple(coords[i] for i in tri) for tri in tris]
    ns=[normal(t) for t in ts]; lengths=[length(n) for n in ns]
    degenerate=sum(a<=max(size*size*1e-14,1e-24) for a in lengths)
    unit=[tuple(x/l for x in n) if l else (0.,0.,0.) for n,l in zip(ns,lengths)]
    zero_edges=sum(length(sub(coords[e.vertices[0]],coords[e.vertices[1]]))<=max(size*1e-9,1e-14) for e in mesh.edges)
    nonadjacent=coplanar=crossing=0;maxarea=maxline=0.
    if tris:
        tree=BVHTree.FromPolygons(coords,tris,all_triangles=True)
        for i,j in tree.overlap(tree):
            if i>=j:continue
            shared=set(tris[i])&set(tris[j])
            if not shared:nonadjacent+=1
            if len(shared)>=2:continue # shared edge cannot cross transversely
            a,b=ts[i],ts[j];na,nb=unit[i],unit[j]
            if lengths[i]==0 or lengths[j]==0:continue
            da=[dot(sub(p,b[0]),nb) for p in a]
            db=[dot(sub(p,a[0]),na) for p in b]
            if min(da)>eps or max(da)<-eps or min(db)>eps or max(db)<-eps:continue
            line=cross(na,nb);s=length(line)
            if max(map(abs,da+db))<=eps and s<1e-4:
                continue # handled independently, including pairs absent from the BVH
            if s<1e-8:continue
            direction=tuple(x/s for x in line);origin=a[0]
            plane_eps=max(size*1e-12,1e-15) if shared else eps
            ia=plane_interval(a,da,direction,origin,plane_eps);ib=plane_interval(b,db,direction,origin,plane_eps)
            if ia is None or ib is None:continue
            span=min(ia[1],ib[1])-max(ia[0],ib[0])
            # Segment-length intersection (point contacts alone are not counted).
            if span>eps*4:
                crossing+=1;maxline=max(maxline,span)
        for i,j in coplanar_pairs(ts,unit,lengths,eps):
            a,b=ts[i],ts[j]
            area=coplanar_area(a,b,unit[i])
            edge=max(length(sub(t[k],t[(k+1)%3])) for t in (a,b) for k in range(3))
            if area>eps*edge*2:
                coplanar+=1;maxarea=max(maxarea,area)
    return dict(nonfinite_vertices=0,degenerate_triangles=degenerate,zero_edges=zero_edges,
                bvh_nonadjacent=nonadjacent,coplanar_overlaps=coplanar,crossings=crossing,
                max_overlap_area=maxarea,max_crossing_length=maxline,
                max_radius_xy=max(math.hypot(p[0],p[1]) for p in coords))
