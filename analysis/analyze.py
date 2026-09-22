"""Read validated 57-column benchmark data; produce a numerical HTML report.

Per-window P95/P99 CANNOT be combined into exact run-wide percentiles. The
report labels arithmetic means of window percentiles honestly.
"""
import argparse
import csv
import html
import math
import statistics
from collections import defaultdict
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from utils.run_benchmark import CSV_COLUMNS


def number(v, field, line):
    if v == "": return None
    try:
        x=float(v)
    except ValueError as exc:
        raise ValueError(f"CSV row {line}: invalid {field}={v!r}") from exc
    if not math.isfinite(x):
        raise ValueError(f"CSV row {line}: nonfinite {field}")
    return x


def load(paths):
    rows=[]; keys=set()
    for path in paths:
        with path.open(newline="",encoding="utf-8-sig") as f:
            reader=csv.DictReader(f)
            if reader.fieldnames != CSV_COLUMNS:
                raise ValueError(f"{path}: mismatched 57-column schema")
            for line,r in enumerate(reader,2):
                if not r['run_id'] or not r['scenario_id'] or r['architecture'] not in ('basic','ai','nginx','haproxy'):
                    raise ValueError(f"{path}:{line}: invalid identifiers")
                if r['phase']!='drain' and r['target_rps']=='':
                    raise ValueError(f"{path}:{line}: missing target_rps")
                total=int(r['total_requests']);ok=int(r['success_requests']);bad=int(r['failed_requests'])
                if total!=ok+bad or min(total,ok,bad)<0:
                    raise ValueError(f"{path}:{line}: inconsistent request counts")
                if not (number(r['window_sec'],'window_sec',line) or 0)>0:
                    raise ValueError(f"{path}:{line}: invalid window_sec")
                token=(r['benchmark_id'],r['run_id'],r['sample_index'])
                if token in keys:
                    raise ValueError(f"{path}:{line}: duplicate benchmark/run/sample id")
                keys.add(token)
                rows.append(r)
    if not rows:raise ValueError('No rows found')
    return rows


def weighted_latency(rows):
    entries=[(number(r['avg_latency_ms'],'avg_latency_ms',0),int(r['total_requests'])) for r in rows]
    valid=[(v,n) for v,n in entries if v is not None and n]
    return sum(v*n for v,n in valid)/sum(n for _,n in valid) if valid else None


def mean_col(rows,col):
    values=[number(r[col],col,0) for r in rows if r[col]!='']
    return statistics.fmean(values) if values else None


def summarize(rows):
    by_run=defaultdict(list)
    for r in rows:by_run[(r['benchmark_id'],r['run_id'])].append(r)
    summary=[]
    for (batch,run),all_rows in by_run.items():
        r0=all_rows[0]
        if len({(r['scenario_id'],r['architecture_variant']) for r in all_rows})>1:
            raise ValueError(f"Run {run} contains multiple scenarios or architecture variants")
        measure=[r for r in all_rows if r['phase']!='drain']
        drain=[r for r in all_rows if r['phase']=='drain']
        if not measure:continue
        t=sum(float(r['window_sec']) for r in measure)
        good=sum(int(r['success_requests']) for r in measure)
        bad=sum(int(r['failed_requests']) for r in measure)
        offered=sum(float(r['actual_rps'])*float(r['window_sec']) for r in measure)
        p95=mean_col(measure,'p95_latency_ms')
        p99=mean_col(measure,'p99_latency_ms')
        invalid=any('invalid experiment window' in r['notes'] for r in measure)
        sla_values=[r['sla_pass'] for r in measure if r['sla_pass']]
        out={
            'benchmark_id':batch,'run_id':run,'scenario_id':r0['scenario_id'],
            'architecture':r0['architecture'],'architecture_variant':r0['architecture_variant'],
            'workload':r0['workload'],'pattern':r0['pattern'],'repeat_index':r0['repeat_index'],
            'target_rps':mean_col(measure,'target_rps'), 'measured_seconds':t,
            'offered_rps':offered/t if t else None,'throughput_rps':good/t if t else None,
            'completed_success':good,'completed_failed':bad,
            'late_completions':sum(int(r['total_requests']) for r in drain),
            'error_rate_pct':100*bad/(good+bad) if good+bad else None,
            'avg_latency_ms':weighted_latency(measure),
            'mean_window_p95_ms':p95,'mean_window_p99_ms':p99,
            'cpu_mean_pct':mean_col(measure,'system_cpu_avg_pct'),
            'ram_mean_pct':mean_col(measure,'system_ram_avg_pct'),
            'sla_all_observed_windows_pass': 'invalid' if invalid else (str(bool(sla_values) and all(v=='true' for v in sla_values)).lower())
        }
        summary.append(out)
    return summary


def fmt(value):
    if value is None or value=='':return '—'
    return f'{value:.2f}' if isinstance(value,float) else str(value)


def chart(data, metric, title):
    # In-document SVG: no external JS, CDN or charts dependencies.
    values=[d[metric] for d in data if isinstance(d[metric],(int,float))]
    if not values:return ''
    maxv=max(1.,max(values)*1.14); width=700;height=max(130,32*len(data)+35)
    parts=[f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="{html.escape(title)}" style="width:100%;height:auto">']
    for i,d in enumerate(data):
        value=d[metric]
        if value is None:continue
        y=12+i*32;length=400*value/maxv
        label=html.escape(d['architecture_variant']+' '+d['scenario_id']+' run '+str(d['repeat_index']))
        parts += [f'<text x="4" y="{y+12}" font-size="11" fill="currentColor">{label[:50]}</text>',
                  f'<rect x="270" y="{y}" width="{length:.1f}" height="17" rx="4" fill="#4f85d5"/>',
                  f'<text x="{min(676,278+length):.1f}" y="{y+12}" font-size="11" fill="currentColor">{value:.2f}</text>']
    return '<h3>'+html.escape(title)+'</h3>'+''.join(parts)+'</svg>'


def report(summary,out):
    columns=list(summary[0]);display=[c for c in columns if c not in ('benchmark_id','run_id')]
    table='<table><thead><tr>'+''.join('<th>'+html.escape(x)+'</th>' for x in display)+'</tr></thead><tbody>'
    for row in summary:
        table+='<tr>'+''.join('<td>'+html.escape(fmt(row[k]))+'</td>' for k in display)+'</tr>'
    table+='</tbody></table>'
    visuals=chart(summary,'throughput_rps','Successful throughput (req/s)')+chart(summary,'mean_window_p95_ms','Mean of window P95 (ms)')
    out.write_text('''<!doctype html><html lang="vi"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Cloud benchmark analysis</title><style>body{font:14px system-ui;max-width:1100px;margin:35px auto;padding:0 16px;color:#17243b}table{border-collapse:collapse;width:100%;display:block;overflow:auto}th,td{border:1px solid #d5deeb;padding:8px;white-space:nowrap}th{background:#e6effc}tr:nth-child(even){background:#f8fafc}.note{background:#fff6df;padding:15px;border-radius:9px}svg{margin:12px 0;display:block}</style></head><body><h1>Cloud benchmark — automated analysis</h1><p class="note">Only recorded measurements are shown, not a ranking of routing algorithms. P95/P99 below are MEANS OF PER-WINDOW PERCENTILES, not a recomputed whole-run percentile. Gateway overhead is unmeasured; the column stays blank. Backend CPU average excludes Gateway/load-generator CPU. Drain completions are counted separately; timeout/failure during drain is not silently discarded.</p>'''+visuals+table+'</body></html>',encoding='utf-8')


def main():
    ap=argparse.ArgumentParser(description='Analyze validated benchmark CSVs')
    ap.add_argument('csv',type=Path,nargs='+')
    ap.add_argument('--output-dir',type=Path,default=Path('results/analysis'))
    args=ap.parse_args()
    args.output_dir.mkdir(parents=True,exist_ok=True)
    summary=summarize(load(args.csv))
    if not summary:raise ValueError('No measurable runs')
    path=args.output_dir/'summary.csv'
    with path.open('w',newline='',encoding='utf-8-sig') as f:
        writer=csv.DictWriter(f,fieldnames=list(summary[0]));writer.writeheader();writer.writerows(summary)
    report(summary,args.output_dir/'report.html')
    print(f'{len(summary)} validated run(s): {path} and {args.output_dir/"report.html"}')


if __name__=='__main__':main()
