export const CHART = {
  primary: '#6e9de6',
  secondary: '#c8c8d0',
  neg: '#ff8a8a',
  pos: '#3ccfbf',
  grid: '#26262e',
  axis: '#8a8a96',
  fontSize: 12,
} as const;

export const chartTooltip = {
  contentStyle: { backgroundColor: '#1a1a20', border: '1px solid #383842', borderRadius: 0, fontSize: 13, color: '#f4f4f6' },
  labelStyle: { color: '#a4a4b0' },
  itemStyle: { color: '#f4f4f6' },
  cursor: { fill: 'rgba(255,255,255,0.04)' },
};

export const chartAxis = { stroke: CHART.axis, fontSize: CHART.fontSize, tickLine: false } as const;

export const chartLegend = { wrapperStyle: { fontSize: 13, color: '#a4a4b0' } };
