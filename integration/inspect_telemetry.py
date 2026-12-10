import json,sys
from telemetry_input import load_csv
df,names,source=load_csv(sys.argv[1]);source.update(start=str(df.timestamp.min()),end=str(df.timestamp.max()),samples=len(df),columns=[str(c) for c in df.columns if c!='timestamp'])
print(json.dumps(source,ensure_ascii=False))
