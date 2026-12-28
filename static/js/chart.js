class GoldChartManager {
  constructor(containerId) {
    this.container = document.getElementById(containerId);
    this.chart = null;
    this.candleSeries = null;
    this.ema14Series = null;
    this.sma50Series = null;
    this.priceLines = [];
  }

  init() {
    if (!this.container || !window.LightweightCharts || this.chart) return;

    this.chart = LightweightCharts.createChart(this.container, {
      width: this.container.clientWidth || 600,
      height: this.container.clientHeight || 400,
      layout: {
        background: { color: "#0e141b" },
        textColor: "#8b9bb0",
      },
      grid: {
        vertLines: { color: "rgba(255,255,255,0.04)" },
        horzLines: { color: "rgba(255,255,255,0.04)" },
      },
      crosshair: { mode: LightweightCharts.CrosshairMode.Normal },
      rightPriceScale: { borderColor: "#1e2936" },
      timeScale: {
        borderColor: "#1e2936",
        timeVisible: true,
        secondsVisible: false,
      },
    });

    this.candleSeries = this.chart.addCandlestickSeries({
      upColor: "#10b981",
      downColor: "#ef4444",
      borderUpColor: "#10b981",
      borderDownColor: "#ef4444",
      wickUpColor: "#10b981",
      wickDownColor: "#ef4444",
    });

    this.ema14Series = this.chart.addLineSeries({
      color: "#f5b942",
      lineWidth: 2,
      priceLineVisible: false,
    });

    this.sma50Series = this.chart.addLineSeries({
      color: "#38bdf8",
      lineWidth: 2,
      priceLineVisible: false,
    });

    window.addEventListener("resize", () => this.resize());
  }

  resize() {
    if (this.chart && this.container && this.container.clientWidth > 0) {
      this.chart.applyOptions({
        width: this.container.clientWidth,
        height: this.container.clientHeight,
      });
    }
  }

  update(chartData, setup, signal) {
    this.init();
    if (!this.chart || !chartData || !chartData.candles || !chartData.candles.length) return;

    this.candleSeries.setData(chartData.candles);
    this.ema14Series.setData(chartData.ema14 || []);
    this.sma50Series.setData(chartData.sma50 || []);

    // Eski SL/TP chiziqlarini tozalash
    this.priceLines.forEach((pl) => this.candleSeries.removePriceLine(pl));
    this.priceLines = [];

    if (setup && setup.entry) {
      const addLine = (price, color, title) => {
        const pl = this.candleSeries.createPriceLine({
          price: Number(price),
          color: color,
          lineWidth: 1,
          lineStyle: LightweightCharts.LineStyle.Dashed,
          axisLabelVisible: true,
          title: title,
        });
        this.priceLines.push(pl);
      };

      addLine(setup.entry, "#f5b942", `ENTRY (${signal})`);
      addLine(setup.sl, "#ef4444", "SL");
      addLine(setup.tp1, "#10b981", "TP1");
      addLine(setup.tp2, "#059669", "TP2");
    }

    this.resize();
  }
}

window.dashChart = new GoldChartManager("dashChartBox");
window.fullChart = new GoldChartManager("fullChartBox");
