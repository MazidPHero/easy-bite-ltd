const canvas = document.querySelector("[data-profit-visual]");
const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

if (canvas && !reducedMotion.matches) {
  const chart = canvas.closest("[data-profit-comparison]");
  const observer = new IntersectionObserver(async ([entry]) => {
    if (!entry.isIntersecting) return;
    observer.disconnect();

    try {
      const context = canvas.getContext("webgl2", { alpha: true, antialias: true, powerPreference: "low-power" });
      if (!context) return;
      const THREE = await import("./vendor/three.module.js");
      createChart(THREE, chart, canvas, context);
    } catch (error) {
      canvas.hidden = true;
      chart.removeAttribute("data-three-ready");
      console.warn("The costing chart is using its CSS fallback.", error);
    }
  }, { rootMargin: "96px" });
  observer.observe(chart);
}

function createChart(THREE, chart, canvas, context) {
  const renderer = new THREE.WebGLRenderer({ canvas, context });
  renderer.setClearColor(0x000000, 0);
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  const scene = new THREE.Scene();
  const camera = new THREE.OrthographicCamera(0, 1, 0, 1, 0.1, 10);
  camera.position.z = 1;
  const geometry = new THREE.PlaneGeometry(1, 1);
  const bars = [...chart.querySelectorAll("[data-profit-bar]")].map(track => {
    const color = getComputedStyle(track).getPropertyValue("--chart-color").trim();
    const mesh = new THREE.Mesh(geometry, new THREE.MeshBasicMaterial({ color, side: THREE.DoubleSide }));
    scene.add(mesh);
    return { track, mesh, width: 0, fill: 0 };
  });

  function paint() {
    for (const bar of bars) {
      const width = bar.width * bar.fill;
      bar.mesh.visible = width > 0;
      bar.mesh.scale.x = width;
      bar.mesh.position.x = width / 2;
    }
    renderer.render(scene, camera);
  }

  function resize() {
    renderer.setSize(chart.clientWidth, chart.clientHeight, false);
    camera.right = chart.clientWidth;
    camera.bottom = chart.clientHeight;
    camera.updateProjectionMatrix();
    for (const bar of bars) {
      bar.width = bar.track.clientWidth;
      bar.mesh.scale.y = bar.track.clientHeight;
      bar.mesh.position.y = bar.track.offsetTop + bar.track.clientHeight / 2;
    }
    paint();
  }

  function update() {
    renderer.setAnimationLoop(null);
    const from = bars.map(bar => bar.fill);
    const to = bars.map(bar => parseFloat(bar.track.style.getPropertyValue("--chart-width") || "0") / 100);
    resize();
    if (reducedMotion.matches || to.every((fill, index) => fill === from[index])) {
      bars.forEach((bar, index) => { bar.fill = to[index]; });
      paint();
      return;
    }

    const started = performance.now();
    renderer.setAnimationLoop(now => {
      const progress = Math.min(1, Math.max(0, (now - started) / 320));
      const eased = 1 - (1 - progress) ** 3;
      bars.forEach((bar, index) => { bar.fill = THREE.MathUtils.lerp(from[index], to[index], eased); });
      paint();
      if (progress === 1) renderer.setAnimationLoop(null);
    });
  }

  const sheet = chart.closest("[data-costing]");
  const sizeObserver = new ResizeObserver(resize);
  canvas.addEventListener("webglcontextlost", () => {
    renderer.setAnimationLoop(null);
    sizeObserver.disconnect();
    sheet.removeEventListener("costing:profit-chart", update);
    canvas.hidden = true;
    chart.removeAttribute("data-three-ready");
  }, { once: true });
  update();
  canvas.hidden = false;
  chart.setAttribute("data-three-ready", "");
  sizeObserver.observe(chart);
  sheet.addEventListener("costing:profit-chart", update);
}
