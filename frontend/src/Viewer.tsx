import { MutableRefObject, Suspense, useEffect, useMemo, useRef, useState } from "react";
import { Canvas, ThreeEvent, useFrame, useThree } from "@react-three/fiber";
import { Html, OrbitControls, useGLTF } from "@react-three/drei";
import * as THREE from "three";
import { api, Pin } from "./api";

type Vec = [number, number, number];
type Mode = "shaded" | "wireframe" | "clay" | "normals";
const MODES: [Mode, string][] = [["shaded", "Обычный"], ["wireframe", "Сетка"], ["clay", "Глина"], ["normals", "Нормали"]];

export interface ModelInfo {
  meshes: number; triangles: number; vertices: number; materials: number;
  textures: [string, number][]; textureMB: number; size: Vec;
}
const fmt = (n: number) => Math.round(n).toLocaleString("ru-RU");

// накладка из рёбер поверх закрашенной модели (для режима «Сетка»)
function makeWire(m: THREE.Mesh, mat: THREE.Material): THREE.Mesh {
  const sk = m as THREE.SkinnedMesh;
  let w: THREE.Mesh;
  if (sk.isSkinnedMesh) {
    const sm = new THREE.SkinnedMesh(m.geometry, mat);
    sm.bind(sk.skeleton, sk.bindMatrix);
    sm.frustumCulled = false;
    w = sm;
  } else {
    w = new THREE.Mesh(m.geometry, mat);
  }
  w.userData.isWire = true;
  w.raycast = () => {};   // пины ставятся по самой модели, а не по накладке
  return w;
}

// Метка-аннотация: нумерованный значок на «ножке» с точкой на поверхности.
// Всегда одного размера на экране, при наведении показывает комментарий,
// а когда точка повёрнута от камеры, приглушается (по сохранённой нормали).
function PinMarker({ pin, index, selected, onSelect }: { pin: Pin; index: number; selected: boolean; onSelect: (id: number) => void }) {
  const anchor = useRef<THREE.Object3D>(null!);
  const [front, setFront] = useState(true);
  const normal = useMemo(
    () => (pin.nx == null || pin.ny == null || pin.nz == null ? null : new THREE.Vector3(pin.nx, pin.ny, pin.nz)),
    [pin.nx, pin.ny, pin.nz]);
  const tmp = useMemo(() => ({ pos: new THREE.Vector3(), dir: new THREE.Vector3() }), []);
  useFrame(({ camera }) => {
    if (!normal) return;
    anchor.current.getWorldPosition(tmp.pos);
    tmp.dir.copy(camera.position).sub(tmp.pos).normalize();
    const f = normal.dot(tmp.dir) > 0.05;   // группа модели только сдвинута, поэтому нормаль можно брать как есть
    if (f !== front) setFront(f);
  });
  const cls = `pin-marker${selected ? " sel" : ""}${pin.resolved ? " done" : ""}${front || selected ? "" : " back"}`;
  return (
    <object3D ref={anchor} position={[pin.x, pin.y, pin.z]}>
      <Html zIndexRange={[30, 0]}>
        <div className={cls}>
          <button className="pin-badge" aria-label={`Метка ${index}: ${pin.text}`}
                  onClick={(e) => { e.stopPropagation(); onSelect(pin.id); }}>{pin.resolved ? "✓" : index}</button>
          <span className="pin-stem" /><span className="pin-dot" />
          <div className="pin-card"><b>{pin.author_name}</b><p>{pin.text}</p>{pin.replies.length > 0 && <span className="pin-replies">💬 {pin.replies.length}</span>}</div>
        </div>
      </Html>
    </object3D>
  );
}

function DraftMarker({ position }: { position: Vec }) {
  return (
    <object3D position={position}>
      <Html zIndexRange={[30, 0]}>
        <div className="pin-marker draft">
          <span className="pin-badge">+</span><span className="pin-stem" /><span className="pin-dot" />
        </div>
      </Html>
    </object3D>
  );
}

function Model({ url, pins, draft, selected, pinMode, mode, onPlace, onSelect, onHome, onInfo }: {
  url: string; pins: Pin[]; draft: Vec | null; selected: number | null; pinMode: boolean; mode: Mode;
  onPlace: (p: Vec, n: Vec | null) => void; onSelect: (id: number) => void; onHome: (p: Vec) => void; onInfo: (i: ModelInfo) => void;
}) {
  const gltf = useGLTF(url);
  const group = useRef<THREE.Group>(null!);
  const camera = useThree((s) => s.camera);
  const { center, radius } = useMemo(() => {
    const box = new THREE.Box3().setFromObject(gltf.scene);
    const sphere = box.getBoundingSphere(new THREE.Sphere());   // описанная сфера: по ней подбираем расстояние до камеры
    return { center: box.getCenter(new THREE.Vector3()), radius: sphere.radius || 1 };
  }, [gltf]);

  useEffect(() => {
    // камера смотрит на модель с запасом 15% так, чтобы описанная сфера целиком влезала в кадр
    const fov = ((camera as THREE.PerspectiveCamera).fov * Math.PI) / 180;
    const dist = (radius / Math.sin(fov / 2)) * 1.15;
    const dir = new THREE.Vector3(0.55, 0.35, 0.75).normalize().multiplyScalar(dist);
    const home: Vec = [dir.x, dir.y, dir.z];
    camera.position.set(...home);
    onHome(home);
    (camera as THREE.PerspectiveCamera).near = radius / 100;
    (camera as THREE.PerspectiveCamera).far = radius * 100;
    camera.updateProjectionMatrix();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [radius, camera]);

  // материалы режимов осмотра; оригинальные материалы модели запоминаем и возвращаем в «Обычном»
  const overrides = useMemo(() => ({
    // «Сетка» = тёмная непрозрачная поверхность (прячет рёбра задней стороны) + светлые рёбра сверху.
    // polygonOffset отодвигает поверхность назад, чтобы линии не мерцали на ней.
    wireSolid: new THREE.MeshStandardMaterial({
      color: "#363b43", roughness: 0.9, metalness: 0, side: THREE.DoubleSide,
      polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1,
    }),
    wireLine: new THREE.MeshBasicMaterial({ color: "#7fd1ff", wireframe: true }),
    clay: new THREE.MeshStandardMaterial({ color: "#d0d0d0", roughness: 0.85, metalness: 0, side: THREE.DoubleSide }),
    normals: new THREE.MeshNormalMaterial({ side: THREE.DoubleSide }),
  }), []);
  useEffect(() => () => { Object.values(overrides).forEach((m) => m.dispose()); }, [overrides]);

  useEffect(() => {
    const meshes: THREE.Mesh[] = [];
    gltf.scene.traverse((o) => {
      const m = o as THREE.Mesh;
      if (!m.isMesh || m.userData.isWire) return;
      if (!m.userData.origMaterial) m.userData.origMaterial = m.material;
      meshes.push(m);
      if (mode === "shaded") m.material = m.userData.origMaterial;
      else if (mode === "wireframe") m.material = overrides.wireSolid;
      else m.material = overrides[mode];
    });
    const wires = mode === "wireframe" ? meshes.map((m) => { const w = makeWire(m, overrides.wireLine); m.add(w); return w; }) : [];
    return () => { wires.forEach((w) => w.removeFromParent()); };
  }, [gltf, mode, overrides]);

  // статистика модели
  useEffect(() => {
    const mats = new Set<THREE.Material>();
    const texs = new Set<THREE.Texture>();
    let tris = 0, verts = 0, meshes = 0;
    gltf.scene.traverse((o) => {
      const m = o as THREE.Mesh;
      if (!m.isMesh || m.userData.isWire) return;
      meshes++;
      const pos = m.geometry.attributes.position;
      if (pos) { verts += pos.count; tris += m.geometry.index ? m.geometry.index.count / 3 : pos.count / 3; }
      const orig = (m.userData.origMaterial ?? m.material) as THREE.Material | THREE.Material[];
      (Array.isArray(orig) ? orig : [orig]).forEach((mat) => {
        mats.add(mat);
        Object.values(mat).forEach((v) => { if (v && (v as THREE.Texture).isTexture) texs.add(v as THREE.Texture); });
      });
    });
    const dims = new Map<string, number>();
    let bytes = 0;
    texs.forEach((t) => {
      const img = t.image as { width?: number; height?: number } | undefined;
      if (img?.width && img?.height) {
        const k = `${img.width}×${img.height}`;
        dims.set(k, (dims.get(k) ?? 0) + 1);
        bytes += img.width * img.height * 4 * (4 / 3);  // RGBA + мипмапы
      }
    });
    const s = new THREE.Box3().setFromObject(gltf.scene).getSize(new THREE.Vector3());
    onInfo({ meshes, triangles: tris, vertices: verts, materials: mats.size,
             textures: Array.from(dims.entries()), textureMB: bytes / 1048576, size: [s.x, s.y, s.z] });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [gltf]);

  const click = (e: ThreeEvent<MouseEvent>) => {
    if (!pinMode || e.delta > 3) return;
    e.stopPropagation();
    const local = group.current.worldToLocal(e.point.clone());
    let n: Vec | null = null;
    if (e.face) {  // нормаль поверхности в системе координат группы; разворачиваем к камере
      const nw = e.face.normal.clone().transformDirection(e.object.matrixWorld);
      if (nw.dot(e.ray.direction) > 0) nw.negate();
      const nl = nw.transformDirection(new THREE.Matrix4().copy(group.current.matrixWorld).invert());
      n = [nl.x, nl.y, nl.z];
    }
    onPlace([local.x, local.y, local.z], n);
  };
  return (
    <group ref={group} position={[-center.x, -center.y, -center.z]}>
      <primitive object={gltf.scene} onClick={click} />
      <group name="pins">
        {pins.map((p, i) => <PinMarker key={p.id} pin={p} index={i + 1} selected={p.id === selected} onSelect={onSelect} />)}
        {draft && <DraftMarker position={draft} />}
      </group>
    </group>
  );
}

// даёт внешнему коду снимок текущего кадра (пины на снимке скрываются)
function Shooter({ capture }: { capture: MutableRefObject<null | (() => string)> }) {
  const { gl, scene, camera } = useThree();
  useEffect(() => {
    capture.current = () => {
      const pins = scene.getObjectByName("pins");
      const was = pins?.visible ?? true;
      if (pins) pins.visible = false;
      gl.render(scene, camera);
      const data = gl.domElement.toDataURL("image/png");
      if (pins) pins.visible = was;
      return data;
    };
    return () => { capture.current = null; };
  }, [gl, scene, camera, capture]);
  return null;
}

export default function Viewer(props: {
  versionId: number; pins: Pin[]; draft: Vec | null; selected: number | null;
  pinMode: boolean; onPlace: (p: Vec, n: Vec | null) => void; onSelect: (id: number) => void;
  shotName: string; allowScreenshot: boolean;
}) {
  const [hints, setHints] = useState(true);
  const [mode, setMode] = useState<Mode>("shaded");
  const [info, setInfo] = useState<ModelInfo | null>(null);
  const [showInfo, setShowInfo] = useState(false);
  const home = useRef<Vec>([3, 2, 4]);
  const controls = useRef<any>(null);
  const capture = useRef<null | (() => string)>(null);
  const resetView = () => {
    const c = controls.current;
    if (!c) return;
    c.object.position.set(...home.current);
    c.target.set(0, 0, 0);
    c.update();
  };
  const screenshot = () => {
    const data = capture.current?.();
    if (!data) return;
    const a = document.createElement("a");
    a.href = data;
    a.download = `${props.shotName || "model"}.png`;
    a.click();
  };

  const [url, setUrl] = useState<string | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let alive = true, objectUrl: string | null = null;
    setUrl(null); setError(""); setInfo(null);
    api.modelBlob(props.versionId)
      .then((b) => { if (alive) { objectUrl = URL.createObjectURL(b); setUrl(objectUrl); } })
      .catch((e) => alive && setError((e as Error).message));
    return () => { alive = false; if (objectUrl) { useGLTF.clear(objectUrl); URL.revokeObjectURL(objectUrl); } };
  }, [props.versionId]);

  if (error) return <div className="viewer empty error">{error}</div>;
  if (!url) return <div className="viewer empty muted">Загрузка модели…</div>;
  return (
    <div className="viewer live" style={{ cursor: props.pinMode ? "crosshair" : "grab" }} onContextMenu={(e) => e.preventDefault()}>
      <Canvas camera={{ fov: 45 }}>
        <color attach="background" args={["#181818"]} />
        <hemisphereLight args={["#ffffff", "#444444", 1.1]} />
        <directionalLight position={[5, 8, 6]} intensity={1.6} />
        <Suspense fallback={null}>
          <Model url={url} pins={props.pins} draft={props.draft} selected={props.selected} pinMode={props.pinMode}
                 mode={mode} onPlace={props.onPlace} onSelect={props.onSelect}
                 onHome={(p) => { home.current = p; }} onInfo={setInfo} />
        </Suspense>
        <OrbitControls ref={controls} makeDefault enableDamping />
        <Shooter capture={capture} />
      </Canvas>

      <div className="viewer-modes" role="group" aria-label="Режим отображения">
        {MODES.map(([k, label]) => (
          <button key={k} className={mode === k ? "on" : ""} aria-pressed={mode === k} onClick={() => setMode(k)}>{label}</button>
        ))}
      </div>
      <div className="viewer-tools">
        <button onClick={() => setShowInfo(!showInfo)} aria-pressed={showInfo} title="Статистика модели">Инфо</button>
        {props.allowScreenshot && <button onClick={screenshot} title="Сохранить снимок текущего вида (PNG)">Скриншот</button>}
        <button onClick={resetView} title="Вернуть камеру в исходное положение">Сбросить вид</button>
        <button onClick={() => setHints(!hints)} aria-pressed={hints} title="Показать или скрыть подсказки">?</button>
      </div>
      {props.pinMode && <div className="viewer-banner">Режим пина: кликните по поверхности модели</div>}

      {showInfo && (
        <div className="viewer-info">
          {!info ? <p>Считаем…</p> : (
            <dl>
              <dt>Треугольники</dt><dd>{fmt(info.triangles)}</dd>
              <dt>Вершины</dt><dd>{fmt(info.vertices)}</dd>
              <dt>Меши / материалы</dt><dd>{info.meshes} / {info.materials}</dd>
              <dt>Габариты</dt><dd>{info.size.map((v) => v.toFixed(2)).join(" × ")} м</dd>
              <dt>Текстуры</dt>
              <dd>{info.textures.length === 0 ? "нет" : info.textures.map(([d, n]) => `${n} × ${d}`).join(", ")}</dd>
              <dt>В видеопамяти</dt><dd>≈ {info.textureMB.toFixed(1)} МБ</dd>
            </dl>
          )}
          {info && info.triangles > 500_000 && <p className="warn">Больше 500 тыс. треугольников: на слабых устройствах может тормозить.</p>}
          {info && info.textureMB > 256 && <p className="warn">Текстуры занимают больше 256 МБ видеопамяти.</p>}
        </div>
      )}

      {hints && (
        <ul className="viewer-hints">
          <li><b>Левая кнопка</b> — вращать</li>
          <li><b>Колесо</b> — приблизить / отдалить</li>
          <li><b>Правая кнопка</b> (или Shift + левая) — сдвинуть</li>
          <li><b>Тач:</b> один палец вращает, два — масштаб и сдвиг</li>
        </ul>
      )}
    </div>
  );
}
