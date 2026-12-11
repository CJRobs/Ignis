import createPlotlyComponent from 'react-plotly.js/factory'
import Plotly from 'plotly.js-basic-dist-min'
import { CN, INK } from '../lib/style'

const Plot = createPlotlyComponent(Plotly)

interface Props {
  title: string
  subtitle?: string
  data: object[]
  height?: number
  layout?: object
  onClick?: (e: never) => void
}

/** A Plotly chart with the platform's dark theme: recessive grid, thin rounded bars, hover on. */
export function Chart({ title, subtitle, data, height = 170, layout = {}, onClick }: Props) {
  return (
    <figure className="chart">
      <figcaption>
        <div className="chart-title">{title}</div>
        {subtitle && <div className="chart-subtitle">{subtitle}</div>}
      </figcaption>
      <Plot
        data={data}
        layout={{
          height,
          margin: { l: 44, r: 8, t: 6, b: 28 },
          paper_bgcolor: 'rgba(0,0,0,0)',
          plot_bgcolor: 'rgba(0,0,0,0)',
          font: { family: CN.fontUi, size: 11, color: INK.secondary },
          xaxis: { gridcolor: INK.grid, linecolor: INK.axis, zeroline: false, fixedrange: true, tickfont: { family: CN.fontMono, size: 10 } },
          yaxis: { gridcolor: INK.grid, linecolor: INK.axis, zeroline: false, fixedrange: true, tickfont: { family: CN.fontMono, size: 10 } },
          bargap: 0.3,
          barcornerradius: 2,
          showlegend: false,
          hoverlabel: { bgcolor: CN.surfaceApp, bordercolor: CN.borderStrong, font: { color: INK.primary, family: CN.fontMono, size: 11 } },
          ...layout,
        }}
        config={{ displayModeBar: false, responsive: true }}
        onClick={onClick as never}
        style={{ width: '100%' }}
        useResizeHandler
      />
    </figure>
  )
}
