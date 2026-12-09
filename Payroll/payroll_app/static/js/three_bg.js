// Interactive Three.js 3D ambient geometry background
(function () {
  const canvas = document.getElementById("bg-canvas");
  if (!canvas || typeof THREE === "undefined") return;

  const renderer = new THREE.WebGLRenderer({ canvas, alpha: true, antialias: true });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.setSize(window.innerWidth, window.innerHeight);

  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(50, window.innerWidth / window.innerHeight, 0.1, 100);
  camera.position.z = 14;

  const ambient = new THREE.AmbientLight(0xffffff, 0.65);
  scene.add(ambient);

  const pointLight = new THREE.PointLight(0x4b5a50, 2.0, 40);
  pointLight.position.set(6, 6, 8);
  scene.add(pointLight);

  const warmLight = new THREE.PointLight(0xe34234, 1.4, 40);
  warmLight.position.set(-7, -5, 6);
  scene.add(warmLight);

  const group = new THREE.Group();
  scene.add(group);

  const geometries = [
    new THREE.IcosahedronGeometry(1.15, 0),
    new THREE.TorusGeometry(0.95, 0.24, 16, 48),
    new THREE.OctahedronGeometry(0.95, 0),
  ];

  const materials = [
    new THREE.MeshStandardMaterial({
      color: 0x4b5a50,
      metalness: 0.35,
      roughness: 0.35,
      transparent: true,
      opacity: 0.28,
      wireframe: true,
    }),
    new THREE.MeshStandardMaterial({
      color: 0x66786c,
      metalness: 0.4,
      roughness: 0.3,
      transparent: true,
      opacity: 0.22,
    }),
    new THREE.MeshStandardMaterial({
      color: 0xe34234,
      metalness: 0.35,
      roughness: 0.3,
      transparent: true,
      opacity: 0.22,
      wireframe: true,
    }),
  ];

  const meshes = [];
  const positions = [
    [-6.5, 3.2, -3],
    [6.8, 2.8, -4],
    [-4.8, -3.5, -2],
    [5.5, -3.2, -3.5],
    [0.4, 4.4, -5],
  ];

  positions.forEach((pos, i) => {
    const mesh = new THREE.Mesh(geometries[i % geometries.length], materials[i % materials.length]);
    mesh.position.set(pos[0], pos[1], pos[2]);
    mesh.userData = {
      baseY: pos[1],
      speed: 0.35 + i * 0.08,
      phase: i * 1.3,
    };
    group.add(mesh);
    meshes.push(mesh);
  });

  let mouseX = 0;
  let mouseY = 0;
  window.addEventListener("mousemove", (e) => {
    mouseX = (e.clientX / window.innerWidth - 0.5) * 2;
    mouseY = (e.clientY / window.innerHeight - 0.5) * 2;
  });

  window.addEventListener("resize", () => {
    camera.aspect = window.innerWidth / window.innerHeight;
    camera.updateProjectionMatrix();
    renderer.setSize(window.innerWidth, window.innerHeight);
  });

  const clock = new THREE.Clock();
  function animate() {
    requestAnimationFrame(animate);
    const t = clock.getElapsedTime();

    meshes.forEach((m) => {
      m.rotation.x += 0.004 * m.userData.speed;
      m.rotation.y += 0.006 * m.userData.speed;
      m.position.y = m.userData.baseY + Math.sin(t * m.userData.speed + m.userData.phase) * 0.45;
    });

    group.rotation.y += (mouseX * 0.14 - group.rotation.y) * 0.04;
    group.rotation.x += (-mouseY * 0.1 - group.rotation.x) * 0.04;

    renderer.render(scene, camera);
  }
  animate();
})();
