// The fog chart: a bell curve for when the passenger reaches the platform. The share of the
// curve after the departure line is the chance of missing the connection.
window.renderFogChart = function renderFogChart(container, data) {
  const { arrival, departure, walk, sd, arriveLabel, readyLabel, departLabel, description } = data;
  const NS = "http://www.w3.org/2000/svg";
  const width = Math.max(container.clientWidth, 260);
  const height = 218;
  const base = 158;
  const peak = 104;

  // Minutes after the first train's expected arrival.
  const ready = walk;
  const leaves = departure - arrival;
  const low = Math.min(-3, ready - 2.8 * sd, leaves - 2);
  const high = Math.max(ready + 2.8 * sd, leaves + 3);
  const x = (minutes) => ((minutes - low) / (high - low)) * width;
  const y = (minutes) => base - peak * Math.exp(-((minutes - ready) ** 2) / (2 * sd * sd));

  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
  svg.setAttribute("height", height);
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", description);
  function add(tag, attributes, text) {
    const node = document.createElementNS(NS, tag);
    for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
    if (text) node.textContent = text;
    svg.append(node);
    return node;
  }
  function area(from, to, className) {
    if (to <= from) return;
    const steps = 80;
    let path = `M${x(from)},${base}`;
    for (let i = 0; i <= steps; i++) {
      const minutes = from + ((to - from) * i) / steps;
      path += `L${x(minutes).toFixed(1)},${y(minutes).toFixed(1)}`;
    }
    add("path", { d: `${path}L${x(to)},${base}Z`, class: className });
  }

  area(low, Math.min(leaves, high), "safe");
  area(Math.max(leaves, low), high, "late");
  add("line", { x1: 0, x2: width, y1: base, y2: base, class: "axis" });
  add("line", { x1: x(0), x2: x(ready), y1: base, y2: base, class: "walk" });
  add("circle", { cx: x(0), cy: base, r: 6, class: "stop" });
  add("circle", { cx: x(ready), cy: base, r: 6, class: "stop" });
  add("line", { x1: x(leaves), x2: x(leaves), y1: 26, y2: base + 8, class: "leaves" });

  container.replaceChildren(svg);
  // Centre each label on its point, but keep it inside the chart.
  function label(minutes, top, text) {
    const node = add("text", { x: 0, y: top }, text);
    const size = node.getComputedTextLength();
    node.setAttribute("x", Math.min(Math.max(x(minutes) - size / 2, 0), width - size));
  }
  label(leaves, 16, departLabel);
  label(0, base + 26, arriveLabel);
  label(ready, base + 48, readyLabel);
};
