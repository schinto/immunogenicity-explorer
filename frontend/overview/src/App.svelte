<script lang="ts">
  import { onMount } from "svelte";

  import { init } from "./charts";

  // Slice 4 delivers the pinned toolchain and its production artifact only.
  // The dashboard panels, linked filters and observation requests arrive in
  // slice 5; nothing here fetches data or claims a complete first view. The
  // status text states exactly that instead of implying a load in progress.
  let chartNode: HTMLDivElement;

  onMount(() => {
    const chart = init(chartNode, null, { renderer: "svg" });
    chart.setOption({
      animation: false,
      grid: { left: 0, right: 0, top: 0, bottom: 0 },
      tooltip: { trigger: "item" },
      xAxis: { type: "value", show: false },
      yAxis: { type: "value", show: false },
      series: [
        { type: "bar", data: [], silent: true },
        { type: "scatter", data: [], silent: true },
      ],
    });
    return () => chart.dispose();
  });
</script>

<section class="overview-entry" aria-label="Overview dashboard">
  <p id="overview-status">Overview dashboard views are not part of this build.</p>
  <div bind:this={chartNode} class="overview-chart-host" aria-hidden="true"></div>
</section>
