export function formatClock12h(date: Date): string {
  const h = date.getHours();
  const hour12 = h % 12 || 12;
  const mins = String(date.getMinutes()).padStart(2, "0");
  const period = h < 12 ? "AM" : "PM";
  return `${hour12}:${mins} ${period}`;
}
