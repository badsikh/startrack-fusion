"""Build a local text index of allowlisted original reports and parameter tables."""
import sys,json,sqlite3,csv
from pathlib import Path
from docx import Document
from openpyxl import load_workbook
from pypdf import PdfReader
from office_compat import xlsx_stream
entries=json.load(sys.stdin);index=Path(sys.argv[1]);errors=[];indexed=0
with sqlite3.connect(index,timeout=30) as db:
 db.execute('CREATE TABLE IF NOT EXISTS documents(id TEXT PRIMARY KEY,name TEXT,source TEXT,content TEXT)')
 for d in entries:
  p=Path(d['path']);ext=p.suffix.lower()
  if p.stat().st_size>12*1024*1024 or ext not in ('.md','.csv','.pdf','.docx','.xlsx','.json'):continue
  try:
   if ext in ('.md','.csv','.json'):text=p.read_text(errors='replace')
   elif ext=='.pdf':text='\n'.join(page.extract_text() or '' for page in PdfReader(p).pages[:100])
   elif ext=='.docx':
    doc=Document(p);text='\n'.join([x.text for x in doc.paragraphs]+[' | '.join(c.text for c in row.cells) for table in doc.tables for row in table.rows])
   else:
    stream=xlsx_stream(p);book=load_workbook(stream,read_only=True,data_only=True);lines=[]
    for sheet in book:
     for row in sheet.iter_rows(min_row=1,max_row=min(sheet.max_row or 20000,20000),max_col=min(sheet.max_column or 50,50),values_only=True):lines.append(' | '.join(str(v) if v is not None else '' for v in row))
    book.close();stream.close();text='\n'.join(lines)
   if text.strip():db.execute('INSERT OR REPLACE INTO documents VALUES(?,?,?,?)',(d['id'],d['name'],d['relative'],text[:2500000]));indexed+=1
  except Exception as exc:errors.append({'name':d['name'],'error':type(exc).__name__})
print(json.dumps({'indexed':indexed,'errors':errors,'note':'纯本地索引；原始遥测大文件供直接下载，不作为全文资料。扫描图片型 PDF 需 OCR 才能检索正文。'},ensure_ascii=False))
