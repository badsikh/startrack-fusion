"""Normalize Windows ZIP member separators in memory; leave backup bytes intact."""
import io,zipfile
from pathlib import Path

def xlsx_stream(path):
 p=Path(path)
 with zipfile.ZipFile(p) as src:
  if sum(x.file_size for x in src.infolist())>256*1024*1024:raise ValueError('Excel 展开后超过 256 MB，请拆分文件。')
  if not any('\\' in x.filename for x in src.infolist()):return p.open('rb')
  out=io.BytesIO()
  with zipfile.ZipFile(out,'w',zipfile.ZIP_DEFLATED) as dest:
   seen=set()
   for item in src.infolist():
    name=item.filename.replace('\\','/')
    if name in seen:raise ValueError('Excel 内部存在重复文件路径。')
    seen.add(name);body=src.read(item)
    if name.endswith('.rels'):body=body.replace(b'\\',b'/')
    dest.writestr(name,body)
 out.seek(0);return out
