import concurrent.futures as cf
import hashlib, io, json, tarfile, tomllib, pathlib, time, urllib.request, gzip
from pathlib import Path

root = Path.cwd()
cache = root / "packages"
cache.mkdir(exist_ok=True)
def log(s):
    print(s, flush=True)
    with (root / "prepare.log").open("a",encoding="utf-8") as f:
        print(s,file=f)


def fetch(url, auth=None, digest=None):
    target = cache / digest.split(":")[1] if digest else None
    if target and target.exists():
        data = target.read_bytes()
        if hashlib.sha256(data).hexdigest() == target.name:
            return data
    for attempt in range(3):
        try:
            req = urllib.request.Request(url)
            if auth:
                req.add_unredirected_header("Authorization", "Bearer " + auth)
                req.add_header("Accept", ", ".join(["application/vnd.oci.image.index.v1+json","application/vnd.oci.image.manifest.v1+json","application/vnd.docker.distribution.manifest.list.v2+json","application/vnd.docker.distribution.manifest.v2+json"]))
            with urllib.request.urlopen(req, timeout=22) as resp:
                data=resp.read()
            if target:
                if hashlib.sha256(data).hexdigest() != target.name:
                    raise ValueError("Digest mismatch")
                target.write_bytes(data)
            return data
        except Exception:
            if attempt==2:raise
            time.sleep(1)


def image(repo,tag):
    dest = cache / (repo.split("/")[-1]+".tar.gz")
    if dest.exists():raise ValueError("Use a fresh staging directory")
    log("Preparing " + repo)
    token=json.loads(fetch("https://auth.docker.io/token?service=registry.docker.io&scope=repository:"+repo+":pull"))["token"]
    base="https://registry-1.docker.io/v2/"+repo+"/"
    index=json.loads(fetch(base+"manifests/"+tag,token))
    if "manifests" in index:
        key=next(m["digest"] for m in index["manifests"] if m.get("platform",{}).get("os")=="linux" and m["platform"]["architecture"]=="amd64")
        index=json.loads(fetch(base+"manifests/"+key,token,key))
    def download(m):
        return fetch(base+"blobs/"+m["digest"],token,m["digest"])
    conf=download(index["config"])
    diffs=json.loads(conf)["rootfs"]["diff_ids"]
    if len(diffs)!=len(index["layers"]):raise ValueError("Layer count")
    with cf.ThreadPoolExecutor(4) as pool,tarfile.open(dest.with_suffix(".part"),"w:gz",compresslevel=1) as out:
        def add(name,data):
            t=tarfile.TarInfo(name);t.size=len(data);out.addfile(t,io.BytesIO(data))
        cname=hashlib.sha256(conf).hexdigest()+".json"
        add(cname,conf)
        names=[]
        for diff,layer in zip(diffs,pool.map(download,index["layers"])):
            if layer[:2]==b"\x1f\x8b":layer=gzip.decompress(layer)
            if "sha256:"+hashlib.sha256(layer).hexdigest()!=diff:raise ValueError("Layer hash")
            name=diff.split(":")[1]+"/layer.tar"
            add(name,layer);names.append(name)
        add("manifest.json",json.dumps([{"Config":cname,"Layers":names,"RepoTags":[repo.removeprefix("library/")+":"+tag]}]).encode())
    dest.with_suffix(".part").replace(dest)
    log("Verified " + repo)
    return dest


def build():
    log("Preparing staging package")
    with tarfile.open(root/"release.tar.gz") as tar:
        pkgs=tomllib.loads(tar.extractfile("uv.lock").read().decode())["package"]
    def wheel(pkg):
        w=next(i for i in pkg["wheels"] if "any.whl" in i["url"] or ("manylinux" in i["url"] and "x86_64" in i["url"] and ("cp312" in i["url"] or "abi3" in i["url"])))
        fetch(w["url"],digest=w["hash"])
        return (cache/w["hash"].split(":")[1], "wheels/"+w["url"].split("/")[-1])
    dest=root/"staging.tar"
    with cf.ThreadPoolExecutor(12) as pool,tarfile.open(dest,"w") as bundle:
        futures=[pool.submit(image,repo,tag) for repo,tag in [("library/python","3.12-slim"),("library/postgres","16-alpine"),("library/nginx","1.28-alpine"),("axllent/mailpit","v1.29")]]
        bundle.add(root/"release.tar.gz","release.tar.gz")
        bundle.add(Path(__file__).with_name("install_staging.py"),"fast.py")
        for path,name in pool.map(wheel,[p for p in pkgs if p["name"] not in {"campusflow-23","pytest","pluggy","iniconfig","pygments","colorama"}]):
            bundle.add(path,name)
        log("Verified Python dependencies")
        for future in futures:
            p=future.result()
            bundle.add(p,p.name)
    log("Package ready: %d MB"%(dest.stat().st_size//1000000))
    return dest


if __name__ == "__main__":
    build()
