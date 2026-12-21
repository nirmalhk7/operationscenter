import type { Bar } from "./contracts.js";

export function indexBarHistory(ordered: Record<string, Bar[]>, windowSize: number) {
  const histories = Object.entries(ordered).map(([symbol, bars]) => {
    const dates = bars.map((bar) => bar.t.slice(0, 10));
    const datesAreOrdered = dates.every((date, index) => index === 0 || dates[index - 1] <= date);
    return { symbol, bars, dates, datesAreOrdered };
  });
  const byDate = Object.fromEntries(histories.map(({ symbol, bars, dates }) => [
    symbol, new Map(bars.map((bar, index) => [dates[index], bar])),
  ]));

  function recentBars(asOf: string): Record<string, Bar[]> {
    return Object.fromEntries(histories.map(({ symbol, bars, dates, datesAreOrdered }) => {
      if (!datesAreOrdered) {
        // Timestamp sorting and date filtering use different comparisons.
        return [symbol, bars.filter((_, index) => dates[index] <= asOf).slice(-windowSize)];
      }
      let start = 0;
      let end = dates.length;
      while (start < end) {
        const middle = start + Math.floor((end - start) / 2);
        if (dates[middle] <= asOf) start = middle + 1;
        else end = middle;
      }
      return [symbol, bars.slice(Math.max(0, start - windowSize), start)];
    }));
  }

  return { byDate, recentBars };
}
