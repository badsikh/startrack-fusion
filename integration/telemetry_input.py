"""Validate user-supplied telemetry without interpreting code or remote paths."""
from pathlib import Path
import hashlib
import pandas as pd
import numpy as np
from office_compat import xlsx_stream

def load_csv(path):
 path=Path(path)
 if path.stat().st_size>64*1024*1024:raise ValueError('遥测 CSV 最大 64 MB。')
 with path.open('rb') as stream:is_excel=stream.read(4)==b'PK\x03\x04'
 if is_excel:
  with xlsx_stream(path) as stream:raw=pd.read_excel(stream,sheet_name=0,engine='openpyxl',nrows=1000001)
 else:raw=pd.read_csv(path)
 if len(raw)>1000000:raise ValueError('单次最多导入 100 万行遥测。')
 if 'param_code' in raw.columns and ('value' in raw.columns or 'raw_value' in raw.columns):
  timecol=next((c for c in ['timestamp','onboard_time_bj','time','时间'] if c in raw),None)
  if not timecol:raise ValueError('长表必须包含 timestamp 或 onboard_time_bj。')
  if 'value' not in raw:raise ValueError('请提供已解码的 value，不能把原始字节 raw_value 直接当作物理量。')
  values=pd.to_numeric(raw['value'],errors='coerce')
  raw['value']=values
  timestamps=pd.to_datetime(raw[timecol],format='mixed',errors='coerce')
  if timestamps.isna().any():raise ValueError('部分时间戳无法解析，请统一格式为北京时间 YYYY-MM-DD HH:MM:SS。')
  if getattr(timestamps.dt,'tz',None):timestamps=timestamps.dt.tz_convert('Asia/Shanghai').dt.tz_localize(None)
  raw['timestamp']=timestamps
  df=raw.pivot_table(index='timestamp',columns='param_code',values='value',aggfunc='last').reset_index()
  names=raw.drop_duplicates('param_code').set_index('param_code')['param_name'].to_dict() if 'param_name' in raw else {}
 else:
  timecol=next((c for c in ['timestamp','onboard_time_bj','time','时间'] if c in raw),None)
  if not timecol:raise ValueError('宽表必须包含 timestamp 列，其余列使用原包遥测代号，如 TMD019。')
  df=raw.rename(columns={timecol:'timestamp'});df['timestamp']=pd.to_datetime(df['timestamp'],format='mixed',errors='coerce')
  if df.timestamp.isna().any():raise ValueError('部分时间戳无法解析。')
  if getattr(df.timestamp.dt,'tz',None):df['timestamp']=df.timestamp.dt.tz_convert('Asia/Shanghai').dt.tz_localize(None)
  names={}
  for c in df:
   if c!='timestamp':df[c]=pd.to_numeric(df[c],errors='coerce')
 df=df.sort_values('timestamp').reset_index(drop=True)
 if df.empty or len(df.columns)<2:raise ValueError('没有可读取的数值遥测。')
 numeric=df.drop(columns='timestamp').to_numpy(dtype=float)
 if np.isinf(numeric).any():raise ValueError('遥测包含无穷值，请检查解码和单位换算。')
 if not np.isfinite(numeric).any():raise ValueError('没有可读取的数值遥测。')
 duplicates=int(df.timestamp.duplicated().sum())
 if duplicates:df=df.groupby('timestamp',as_index=False).last()
 return df,names,{'format':'xlsx-first-sheet' if is_excel else 'csv','kind':'uploaded','label':'用户导入遥测','file':path.name,'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'rawRows':len(raw),'duplicateTimeRowsMerged':duplicates,'parameters':len(df.columns)-1,'warning':'按用户指定卫星与原包型号配置分析；原始数据真实性由提供方核实。未提供单位的字段须与原包遥测定义一致。'}
