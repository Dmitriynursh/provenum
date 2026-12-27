// Какие виды ECharts подключены: один список для экрана (холст) и выгрузки (SVG).
import { BarChart, FunnelChart, LineChart, MapChart, PieChart, ScatterChart } from "echarts/charts";
import { AriaComponent, GeoComponent, GraphicComponent, GridComponent, LegendComponent, MarkLineComponent, TitleComponent, TooltipComponent, VisualMapComponent } from "echarts/components";
import * as echarts from "echarts/core";

export function useKinds(renderer: Parameters<typeof echarts.use>[0] extends infer P ? (P extends unknown[] ? never : P) : never): void {
  echarts.use([BarChart, LineChart, PieChart, ScatterChart, FunnelChart, MapChart, GridComponent, TooltipComponent, LegendComponent, TitleComponent, AriaComponent, GeoComponent, VisualMapComponent, MarkLineComponent, GraphicComponent, renderer]);
}
