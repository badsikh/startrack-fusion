# {report_title}

## 一、报告信息

| 项目 | 内容 |
| --- | --- |
{report_information_rows}

## 二、初步结论

{limited_conclusion}

## 三、核心指标

| 指标 | 结果 | 说明 |
| --- | ---: | --- |
{core_metric_rows}

### 候选事件参数与筛选证据

![候选事件参数与筛选证据](assets/candidate_parameter_evidence.png)

> 参考线仅表示当前筛选参数，尚未获得领域批准；散点不代表连续衰降趋势。

## 四、候选证据概览

### 拒绝原因汇总

| 拒绝原因 | 计数 |
| --- | ---: |
{rejection_reason_rows}

### 候选证据按日分布

| 北京日期 | 候选数 | 有效数 | 拒绝数 | 主要拒绝原因 |
| --- | ---: | ---: | ---: | --- |
{daily_evidence_rows}

![候选证据按日分布](assets/candidate_daily_distribution.png)

> 按日分布只汇总已有候选证据，不表示逐日数据覆盖，也不表示衰降趋势。

## 五、候选事件明细

| 北京时间 | 原始候选电流 | 滤波判据电流 | 母线电压 | 帆板太阳夹角 | 筛选结果 | 原因 |
| --- | ---: | ---: | ---: | ---: | --- | --- |
{evidence_rows}

## 六、数据质量与筛选方法

### 数据质量

| 项目 | 结果 |
| --- | ---: |
{quality_rows}

### 候选事件参数

| 参数 | 值 |
| --- | --- |
{candidate_rule_rows}

### 有效证据筛选参数

| 参数 | 值 |
| --- | --- |
{filter_rule_rows}

## 七、证据边界与复核建议

### 证据边界

{boundary_rows}

### 复核建议

{review_recommendation_rows}
