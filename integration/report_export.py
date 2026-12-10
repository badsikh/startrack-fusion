"""LiSi workflow adapter: preserve diagnosis, attach evidence charts, archive exports."""
import csv,json,sys,re
from pathlib import Path
from xml.sax.saxutils import escape
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib import font_manager
from docx import Document
from docx.shared import Inches
from docx.oxml.ns import qn
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.lib import colors
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import SimpleDocTemplate,Paragraph,Spacer,Image,Table,TableStyle,PageBreak
p=Path(sys.argv[1]);result=json.loads((p/'evidence.json').read_text());text=(p/'report.md').read_text()
font=Path('/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf')
if not font.exists():font=Path(sys.executable).parent.parent/'fonts/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc'
font_manager.fontManager.addfont(str(font));cn=font_manager.FontProperties(fname=str(font)).get_name()
plt.rcParams['font.family']=['DejaVu Sans',cn];plt.rcParams['axes.unicode_minus']=False
pdfmetrics.registerFont(TTFont('Chinese',str(font)))
latin=Path('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf')
if not latin.exists():latin=Path(sys.executable).parent.parent/'fonts/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'
pdfmetrics.registerFont(TTFont('Latin',str(latin)))
charts=[]
for i,c in enumerate(result['charts'][:12]):
 fig,ax=plt.subplots(figsize=(8,2.8));ax.plot(range(len(c['values'])),c['values'],color='#168f87',linewidth=1.2)
 ax.set_title(c['name']+' · '+c['code']);ax.set_xlabel('时间顺序（展示采样）');ax.grid(alpha=.2)
 if len(c['times'])>1:
  idx=[0,len(c['times'])//2,len(c['times'])-1];ax.set_xticks(idx,[str(c['times'][j])[5:19] for j in idx],fontsize=8)
 fig.tight_layout();f=p/f'trend-{i}.png';fig.savefig(f,dpi=130);plt.close(fig);charts.append(f)
def plain(s):return re.sub(r'[*`#]','',s).strip()
doc=Document();style=doc.styles['Normal'];style.font.name='Calibri';style.element.rPr.rFonts.set(qn('w:eastAsia'),'微软雅黑')
lines_doc=text.splitlines();j=0
while j<len(lines_doc):
 line=lines_doc[j]
 if line.startswith('|'):
  rows=[]
  while j<len(lines_doc) and lines_doc[j].startswith('|'):
   cells=[plain(x.strip()) for x in lines_doc[j].strip('|').split('|')]
   if not all(re.fullmatch(r'[:\- ]+',x or '-') for x in cells):rows.append(cells)
   j+=1
  if rows:
   table=doc.add_table(rows=len(rows),cols=max(len(r) for r in rows));table.style='Table Grid'
   for ri,row in enumerate(rows):
    for ci,cell in enumerate(row):table.cell(ri,ci).text=cell
  continue
 if line.startswith('#'):doc.add_heading(plain(line),level=min(3,len(line)-len(line.lstrip('#'))))
 else:doc.add_paragraph(plain(line))
 j+=1
doc.add_heading('遥测趋势',level=1)
for f in charts:doc.add_picture(str(f),width=Inches(6))
doc.save(p/'report.docx')
styles={0:ParagraphStyle('body',fontName='Chinese',fontSize=9.5,leading=15,wordWrap='CJK',spaceAfter=5),1:ParagraphStyle('title',fontName='Chinese',fontSize=19,leading=28,spaceAfter=14),2:ParagraphStyle('heading',fontName='Chinese',fontSize=12,leading=20,spaceBefore=13,spaceAfter=7)}
def inline(s):
 s=escape(plain(s))
 return re.sub(r'[^\u2e80-\ua4cf\uac00-\ud7af\uf900-\ufaff\uff00-\uffef]+',lambda m:'<font name="Latin">'+m.group(0)+'</font>',s)
flow=[];lines=text.splitlines();i=0
while i<len(lines):
 line=lines[i]
 if line.startswith('|'):
  table=[]
  while i<len(lines) and lines[i].startswith('|'):
   cells=[x.strip() for x in lines[i].strip('|').split('|')]
   if not all(re.fullmatch(r'[:\- ]+',x or '-') for x in cells):table.append([Paragraph(inline(x),styles[0]) for x in cells])
   i+=1
  if table:
   width=460/len(table[0]);t=Table(table,colWidths=[width]*len(table[0]),repeatRows=1);t.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),colors.HexColor('#e4efed')),('GRID',(0,0),(-1,-1),.3,colors.HexColor('#c9d7d4')),('VALIGN',(0,0),(-1,-1),'TOP'),('LEFTPADDING',(0,0),(-1,-1),7),('TOPPADDING',(0,0),(-1,-1),5)]));flow.extend([t,Spacer(1,9)])
  continue
 level=1 if line.startswith('# ') else 2 if line.startswith('#') else 0
 flow.append(Paragraph(inline(line),styles[level]) if line else Spacer(1,5));i+=1
if charts:flow.extend([PageBreak(),Paragraph(inline('遥测趋势与证据图表'),styles[1])])
for f in charts:flow.extend([Image(str(f),width=460,height=161),Spacer(1,12)])
def page_number(canvas,doc):
 canvas.setFont('Helvetica',8);canvas.setFillColor(colors.HexColor('#6c7f85'));canvas.drawString(68,35,'STARTRACK | '+result['source']['kind'].upper());canvas.drawRightString(530,35,str(doc.page))
SimpleDocTemplate(str(p/'report.pdf'),title=result['title'],author='Startrack',topMargin=50,bottomMargin=55,leftMargin=65,rightMargin=65).build(flow,onFirstPage=page_number,onLaterPages=page_number)
with (p/'telemetry.csv').open('w',newline='',encoding='utf-8-sig') as f:
 w=csv.writer(f);w.writerow(['来源','参数','名称','展示采样时间（北京时间/预测分钟）','值'])
 for c in result['charts']:
  for t,v in zip(c['times'],c['values']):w.writerow([result['source']['label'],c['code'],c['name'],t,v])

from specialist_export import export_specialist
export_specialist(p,result)

# Spreadsheet delivery uses the same evidence as the PDF/Word report.
from openpyxl import Workbook
from openpyxl.styles import Font,PatternFill,Alignment
book=Workbook();meta=book.active;meta.title='数据来源'
def cell(v):
 if isinstance(v,(dict,list)):v=json.dumps(v,ensure_ascii=False)
 if isinstance(v,str) and v.startswith(('=','+','-','@')):v="'"+v
 return v
meta.append(['项目','值'])
for key,value in result['source'].items():meta.append([key,cell(value)])
meta.append(['算法',result['algorithm']]);meta.append(['配置哈希',result['configSha256']])
metrics=book.create_sheet('参数判读');metrics.append(['参数','名称','最小值','最大值','样本数','异常数','判读','判据来源'])
for m in result['metrics']:metrics.append([cell(m.get(k)) for k in ['code','name','min','max','samples','abnormal','status','rule']])
series=book.create_sheet('展示采样');series.append(['参数','名称','时间（北京时间或预测分钟）','值'])
for c in result['charts']:
 for t,v in zip(c['times'],c['values']):series.append([cell(c['code']),cell(c['name']),cell(t),v])
for sheet in book:
 sheet.freeze_panes='A2';sheet.auto_filter.ref=sheet.dimensions
 for item in sheet[1]:item.font=Font(bold=True,color='FFFFFF');item.fill=PatternFill('solid',fgColor='183F42')
 for column in sheet.columns:sheet.column_dimensions[column[0].column_letter].width=26
book.save(p/'telemetry.xlsx')

# The original shared pptx workflow now exports current diagnostic evidence.
import subprocess
subprocess.run(['node',str(Path(__file__).parent/'presentation/export.cjs'),str(p)],check=True,timeout=25,stdout=subprocess.DEVNULL)
