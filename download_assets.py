import hashlib,json,tarfile,io,urllib.request
from pathlib import Path
base=Path(__file__).resolve().parent/'static/vendor';base.mkdir(parents=True,exist_ok=True)
records={}
for package,member,target in [('chart.js','package/dist/chart.umd.js','chart.umd.js'),('htmx.org','package/dist/htmx.min.js','htmx.min.js')]:
    with urllib.request.urlopen('https://registry.npmjs.org/'+package+'/latest') as r: meta=json.load(r)
    with urllib.request.urlopen(meta['dist']['tarball']) as r: archive=r.read()
    with tarfile.open(fileobj=io.BytesIO(archive),mode='r:gz') as tar:
        content=tar.extractfile(member).read();(base/target).write_bytes(content)
        for lic in ['package/LICENSE.md','package/LICENSE','package/LICENSE.txt','package/LICENSE.md.txt']:
            try: (base/(package.replace('.','-')+'-LICENSE.txt')).write_bytes(tar.extractfile(lic).read());break
            except KeyError: pass
    records[package]={'version':meta['version'],'sha256':hashlib.sha256(content).hexdigest()}
for url,target in [('https://raw.githubusercontent.com/google/fonts/main/ofl/notosansbengali/NotoSansBengali%5Bwdth,wght%5D.ttf','NotoSansBengali.ttf'),('https://raw.githubusercontent.com/google/fonts/main/ofl/notosansbengali/OFL.txt','NotoSansBengali-OFL.txt')]:
    with urllib.request.urlopen(url) as r: content=r.read()
    (base/target).write_bytes(content)
(base/'versions.json').write_text(json.dumps(records,indent=2),encoding='utf-8')
print('Local chart, HTMX and Bengali font assets ready.')
