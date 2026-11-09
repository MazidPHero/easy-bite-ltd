const visual = document.querySelector("[data-profit-visual]");

if (visual) {
  const sheet = visual.closest("[data-costing]");
  const panel = visual.closest(".costing-profit-panel");
  let update = null;
  let latest = {
    values: JSON.parse(document.getElementById("costing-state").textContent).result.profit_chart,
    pending: false,
  };

  sheet.addEventListener("costing:profit-chart", event => {
    latest = event.detail;
    update?.(latest);
  });

  const observer = new IntersectionObserver(async ([entry]) => {
    if (!entry.isIntersecting) return;
    observer.disconnect();

    const canvas = visual.querySelector("canvas");
    try {
      const context = canvas.getContext("webgl2", { alpha: true, antialias: true, powerPreference: "low-power" });
      if (!context) return;
      const THREE = await import("./vendor/three.module.js");
      update = createChart(THREE, panel, visual, canvas, context);
      update(latest);
    } catch (error) {
      visual.hidden = true;
      panel.removeAttribute("data-three-ready");
      console.warn("The costing chart is using its CSS fallback.", error);
    }
  }, { rootMargin: "96px" });

  observer.observe(panel);
}

function createChart(THREE, panel, host, canvas, context) {
  const renderer = new THREE.WebGLRenderer({ canvas, context, alpha: true, antialias: true });
  const scene = new THREE.Scene();
  const camera = new THREE.OrthographicCamera(-4, 4, 1.36, -1.36, 0.1, 25);
  camera.position.set(1.85, 1.65, 10);
  camera.lookAt(0, 0, 0);
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));

  const light = new THREE.DirectionalLight(0xffffff, 2.0);
  light.position.set(-3, 5, 5);
  scene.add(light, new THREE.HemisphereLight(0xffffff, 0x9eb7ae, 1.5));

  const geometry = new THREE.BoxGeometry(0.85, 1, 0.66);
  const colors = [
    ["landed", 0x536f85],
    ["sales", 0x248879],
    ["profit", 0x167758],
  ];
  const bars = colors.map(([key, color]) => {
    const mesh = new THREE.Mesh(geometry, new THREE.MeshLambertMaterial({ color }));
    mesh.visible = false;
    scene.add(mesh);
    return { key, color, mesh, height: 0 };
  });

  const guides = new THREE.Group();
  const guideMaterial = new THREE.LineBasicMaterial({ color: 0xd7e8e0 });
  for (const height of [-0.9, -0.45, 0, 0.45, 0.9]) {
    const positions = [new THREE.Vector3(-3, height, -0.4), new THREE.Vector3(3, height, -0.4)];
    guides.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints(positions), guideMaterial));
  }
  scene.add(guides);
  const baseline = new THREE.Line(
    new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(-3, 0, 0), new THREE.Vector3(3, 0, 0)]),
    new THREE.LineBasicMaterial({ color: 0x9eb8af }),
  );
  scene.add(baseline);

  let zero = -0.9;
  let available = true;
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

  function paint(baselineHeight, heights) {
    zero = baselineHeight;
    baseline.position.y = zero;
    bars.forEach((bar, index) => {
      bar.height = heights[index];
      bar.mesh.visible = Math.abs(bar.height) > 0.001;
      bar.mesh.scale.y = Math.max(0.001, Math.abs(bar.height));
      bar.mesh.position.y = zero + bar.height / 2;
      bar.mesh.material.color.setHex(bar.height < 0 ? 0xb13e34 : bar.color);
    });
    renderer.render(scene, camera);
  }

  function resize() {
    if (host.hidden || !available) return;
    const width = host.clientWidth;
    const height = host.clientHeight;
    if (!width || !height) return;
    const halfWidth = 1.36 * width / height;
    camera.left = -halfWidth;
    camera.right = halfWidth;
    camera.updateProjectionMatrix();
    const spacing = Math.min(2.08, halfWidth * 0.53);
    bars.forEach((bar, index) => { bar.mesh.position.x = (index - 1) * spacing; });
    guides.scale.x = baseline.scale.x = Math.min(1.45, halfWidth / 3);
    renderer.setSize(width, height, false);
    renderer.render(scene, camera);
  }

  const sizeObserver = new ResizeObserver(resize);
  sizeObserver.observe(host);
  canvas.addEventListener("webglcontextlost", () => {
    available = false;
    renderer.setAnimationLoop(null);
    sizeObserver.disconnect();
    host.hidden = true;
    panel.removeAttribute("data-three-ready");
  }, { once: true });

  return function update({ values, pending }) {
    if (!available) return;
    host.toggleAttribute("data-updating", pending);
    if (pending) return;

    const amounts = bars.map(bar => values?.[bar.key]).filter(Number.isFinite);
    host.hidden = !amounts.length;
    panel.toggleAttribute("data-three-ready", !host.hidden);
    renderer.setAnimationLoop(null);
    if (host.hidden) return;

    resize();
    const lower = Math.min(0, ...amounts);
    const upper = Math.max(0, ...amounts);
    const unit = 1.8 / (upper - lower || 1);
    const nextZero = -0.9 - lower * unit;
    const heights = bars.map(bar => (values?.[bar.key] ?? 0) * unit);
    const fromZero = zero;
    const fromHeights = bars.map(bar => bar.height);

    if (reducedMotion.matches || (nextZero === zero && heights.every((height, index) => height === fromHeights[index]))) {
      paint(nextZero, heights);
      return;
    }

    const started = performance.now();
    renderer.setAnimationLoop(now => {
      const progress = Math.min(1, Math.max(0, (now - started) / 620));
      const eased = 1 - (1 - progress) ** 3;
      paint(
        THREE.MathUtils.lerp(fromZero, nextZero, eased),
        heights.map((height, index) => THREE.MathUtils.lerp(fromHeights[index], height, eased)),
      );
      if (progress === 1) renderer.setAnimationLoop(null);
    });
  };
}
