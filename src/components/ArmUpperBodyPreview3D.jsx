import { useEffect, useRef, useState } from 'react';
import * as THREE from 'three';
import { Minus, Plus, RotateCcw } from 'lucide-react';
import { G1_ARM_JOINT_NAMES } from '../sim/g1ArmTrajectory.js';
import { G1_ARM_JOINT_LIMITS, G1_WAIST_YAW_LIMITS } from '../sim/g1ArmJointLimits.js';
import {
  composeMujocoJointQuaternion,
  G1_ARM_PREVIEW_MESH_PATH,
  G1_ARM_PREVIEW_MODEL_PATH,
} from '../sim/g1MeshRigAxes.js';
import { loadG1MeshRig } from './G1Simulation3D.jsx';

const VISIBLE_UPPER_BODY_LINKS = new Set([
  'pelvis',
  'torso_link',
  'head_link',
  'left_shoulder_pitch_link',
  'left_shoulder_roll_link',
  'left_shoulder_yaw_link',
  'left_elbow_link',
  'left_wrist_roll_rubber_hand',
  'right_shoulder_pitch_link',
  'right_shoulder_roll_link',
  'right_shoulder_yaw_link',
  'right_elbow_link',
  'right_wrist_roll_rubber_hand',
]);

const INITIAL_VIEW = Object.freeze({
  yaw: 0,
  pitch: 0,
  distance: 2.25,
  targetX: 0,
  targetY: 0,
  targetZ: 0,
});
const INITIAL_POSE = Object.freeze([0.35, 0.18, 0, 0.87, 0, 0.35, -0.18, 0, 0.87, 0]);

function getJointLabel(name) {
  return name
    .replace(/_joint$/, '')
    .split('_')
    .map((word) => word[0].toUpperCase() + word.slice(1))
    .join(' ');
}

function visibleRobotBounds(robot) {
  const bounds = new THREE.Box3();
  robot.updateWorldMatrix(true, true);
  robot.traverse((object) => {
    if (!object.isMesh || !object.geometry) return;
    let ancestor = object;
    while (ancestor && ancestor.visible) ancestor = ancestor.parent;
    if (ancestor) return;
    if (!object.geometry.boundingBox) object.geometry.computeBoundingBox();
    if (object.geometry.boundingBox) {
      bounds.union(new THREE.Box3().copy(object.geometry.boundingBox).applyMatrix4(object.matrixWorld));
    }
  });
  return bounds;
}

const WAIST_YAW_JOINT_NAME = 'waist_yaw_joint';
const PREVIEW_JOINT_NAMES = [...G1_ARM_JOINT_NAMES, WAIST_YAW_JOINT_NAME];

function applyArmPose(joints, targets, waistYaw) {
  G1_ARM_JOINT_NAMES.forEach((name, index) => {
    const joint = joints[name];
    if (!joint) return;
    const [minimum, maximum] = G1_ARM_JOINT_LIMITS[index];
    const radians = THREE.MathUtils.clamp(targets[index] ?? INITIAL_POSE[index], minimum, maximum);
    joint.quaternion.copy(composeMujocoJointQuaternion(
      joint.userData.baseQuaternion,
      joint.userData.rotationAxis,
      radians,
    ));
  });
  const waistJoint = joints[WAIST_YAW_JOINT_NAME];
  if (waistJoint) {
    waistJoint.quaternion.copy(composeMujocoJointQuaternion(
      waistJoint.userData.baseQuaternion,
      waistJoint.userData.rotationAxis,
      THREE.MathUtils.clamp(waistYaw ?? 0, ...G1_WAIST_YAW_LIMITS),
    ));
  }
}


function addJointHandles(joints) {
  const handles = [];
  PREVIEW_JOINT_NAMES.forEach((name) => {
    const joint = joints[name];
    if (!joint) return;
    const color = name === WAIST_YAW_JOINT_NAME
      ? 0xf59e0b
      : name.startsWith('left_') ? 0x0284c7 : 0xdb2777;
    const handle = new THREE.Mesh(
      new THREE.SphereGeometry(name === WAIST_YAW_JOINT_NAME ? 0.048 : 0.034, 24, 18),
      new THREE.MeshStandardMaterial({
        color,
        emissive: color,
        emissiveIntensity: 0.2,
        roughness: 0.2,
        metalness: 0.04,
      }),
    );
    handle.name = `arm-joint-handle-${name}`;
    handle.userData.armJointName = name;
    handle.userData.label = getJointLabel(name);
    handle.userData.baseColor = color;
    handle.renderOrder = 5;
    const side = name.startsWith('left_') ? 1 : -1;
    if (name === WAIST_YAW_JOINT_NAME) {
      handle.position.set(0, 0.02, 0.22);
    } else {
      if (name.includes('shoulder_pitch')) handle.position.set(side * 0.075, 0, 0.015);
      if (name.includes('shoulder_roll')) handle.position.set(0, 0.075, 0.025);
      if (name.includes('shoulder_yaw')) handle.position.set(side * 0.012, 0.025, 0.015);
      if (name.includes('elbow')) handle.position.set(side * 0.025, -0.035, 0.015);
      if (name.includes('wrist_roll')) handle.position.set(0, -0.075, 0);
      if (!name.includes('shoulder_yaw')) handle.position.x += side * 0.012;
    }
    joint.add(handle);
    handles.push(handle);
  });
  return handles;
}

function addStationaryWaistReference(waistYawJoint) {
  const pelvis = waistYawJoint?.parent;
  if (!pelvis) return;

  const reference = new THREE.Group();
  reference.name = 'stationary-waist-yaw-reference';
  reference.position.copy(waistYawJoint.position);
  reference.position.y -= 0.035;

  const material = new THREE.MeshStandardMaterial({
    color: 0x22d3ee,
    emissive: 0x0e7490,
    emissiveIntensity: 0.35,
    roughness: 0.3,
    metalness: 0.15,
  });
  const ring = new THREE.Mesh(
    new THREE.TorusGeometry(0.16, 0.009, 10, 48),
    material,
  );
  ring.name = 'stationary-waist-yaw-reference-ring';
  ring.rotation.x = Math.PI / 2;
  ring.renderOrder = 4;
  reference.add(ring);

  const index = new THREE.Mesh(
    new THREE.SphereGeometry(0.022, 16, 12),
    material,
  );
  index.name = 'stationary-waist-yaw-reference-index';
  index.position.set(0, 0, 0.16);
  index.renderOrder = 5;
  reference.add(index);

  pelvis.add(reference);
}

function getJointHandleAtPointer(handles, camera, canvas, event) {
  const bounds = canvas.getBoundingClientRect();
  const worldPosition = new THREE.Vector3();
  let closestHandle = null;
  let closestDistance = 28;

  handles.forEach((handle) => {
    handle.getWorldPosition(worldPosition);
    worldPosition.project(camera);
    if (worldPosition.z < -1 || worldPosition.z > 1) return;
    const screenX = bounds.left + ((worldPosition.x + 1) / 2) * bounds.width;
    const screenY = bounds.top + ((1 - worldPosition.y) / 2) * bounds.height;
    const distance = Math.hypot(event.clientX - screenX, event.clientY - screenY);
    if (distance < closestDistance) {
      closestDistance = distance;
      closestHandle = handle;
    }
  });

  return closestHandle;
}

export default function ArmUpperBodyPreview3D({
  targets,
  waistYaw = 0,
  onJointChange,
}) {
  const [renderError, setRenderError] = useState('');
  const [activeJointLabel, setActiveJointLabel] = useState('');
  const mountRef = useRef(null);
  const targetsRef = useRef({ targets, waistYaw });
  const changeCallbackRef = useRef(onJointChange);
  const viewRef = useRef({ ...INITIAL_VIEW });
  const initialViewRef = useRef({ ...INITIAL_VIEW });
  const cameraRef = useRef(null);
  const pointerStatesRef = useRef(new Map());
  const jointDragRef = useRef(null);
  const hoveredHandleRef = useRef(null);
  const selectedHandleRef = useRef(null);

  useEffect(() => {
    targetsRef.current = { targets, waistYaw };
  }, [targets, waistYaw]);

  useEffect(() => {
    changeCallbackRef.current = onJointChange;
  }, [onJointChange]);

  useEffect(() => {
    const mount = mountRef.current;
    if (!mount) return undefined;

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(36, 1, 0.05, 50);
    cameraRef.current = camera;

    let renderer;
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    } catch (error) {
      console.error('The upper-body arm preview could not initialize WebGL.', error);
      const errorFrame = window.requestAnimationFrame(() => {
        if (mount.isConnected) setRenderError('3D preview unavailable: WebGL could not be initialized.');
      });
      return () => window.cancelAnimationFrame(errorFrame);
    }
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setClearColor(0xf1f5f9, 0);
    renderer.domElement.style.position = 'absolute';
    renderer.domElement.style.inset = '0';
    renderer.domElement.style.display = 'block';
    renderer.domElement.style.width = '100%';
    renderer.domElement.style.height = '100%';
    renderer.domElement.style.touchAction = 'none';
    renderer.domElement.style.cursor = 'grab';
    renderer.domElement.tabIndex = 0;
    renderer.domElement.setAttribute(
      'aria-label',
      '3D upper-body preview. Drag a joint marker to pose it, or drag empty space to orbit around the robot.',
    );
    mount.appendChild(renderer.domElement);

    scene.add(new THREE.HemisphereLight(0xffffff, 0x64748b, 2.5));
    const keyLight = new THREE.DirectionalLight(0xffffff, 3.2);
    keyLight.position.set(-3, 5, 6);
    scene.add(keyLight);
    const fillLight = new THREE.DirectionalLight(0xffffff, 1.8);
    fillLight.position.set(4, 1, 3);
    scene.add(fillLight);

    let robot = null;
    let joints = {};
    let handles = [];
    let disposed = false;
    let animationFrame = 0;
    const resize = () => {
      const width = Math.max(1, mount.clientWidth);
      const height = Math.max(1, mount.clientHeight);
      camera.aspect = width / height;
      camera.updateProjectionMatrix();
      renderer.setSize(width, height, false);
      if (robot) fitCamera(robot);
    };

    const view = viewRef.current;
    const updateCamera = () => {
      camera.position.set(
        view.targetX + Math.sin(view.yaw) * Math.cos(view.pitch) * view.distance,
        view.targetY + Math.sin(view.pitch) * view.distance,
        view.targetZ + Math.cos(view.yaw) * Math.cos(view.pitch) * view.distance,
      );
      camera.lookAt(view.targetX, view.targetY, view.targetZ);
    };
    const fitCamera = (model) => {
      model.updateWorldMatrix(true, true);
      const bounds = visibleRobotBounds(model);
      if (bounds.isEmpty()) return;
      const center = bounds.getCenter(new THREE.Vector3());
      const size = bounds.getSize(new THREE.Vector3());
      view.targetX = center.x;
      view.targetY = center.y;
      view.targetZ = center.z;
      const verticalFov = THREE.MathUtils.degToRad(camera.fov);
      const horizontalFov = 2 * Math.atan(Math.tan(verticalFov / 2) * camera.aspect);
      const distance = Math.max(
        size.y / (2 * Math.tan(verticalFov / 2)),
        size.x / (2 * Math.tan(horizontalFov / 2)),
      ) * 1.2;
      view.distance = THREE.MathUtils.clamp(distance, 1.4, 4.5);
      initialViewRef.current = { ...view };
      updateCamera();
    };

    const resizeObserver = new ResizeObserver(resize);
    resizeObserver.observe(mount);
    resize();

    const onPointerDown = (event) => {
      renderer.domElement.focus({ preventScroll: true });
      const handle = getJointHandleAtPointer(handles, camera, renderer.domElement, event);
      if (handle && event.button === 0) {
        const wasSelected = selectedHandleRef.current === handle;
        if (selectedHandleRef.current && selectedHandleRef.current !== handle) {
          selectedHandleRef.current.scale.setScalar(1);
          selectedHandleRef.current.material.emissiveIntensity = 0.2;
        }
        selectedHandleRef.current = handle;
        setActiveJointLabel(handle.userData.label);
        const material = handle.material;
        material.emissiveIntensity = 0.85;
        handle.scale.setScalar(1.28);
        jointDragRef.current = {
          jointName: handle.userData.armJointName,
          pointerId: event.pointerId,
          lastX: event.clientX,
          lastY: event.clientY,
          wasSelected,
          moved: false,
          handle,
        };
        renderer.domElement.style.cursor = 'grabbing';
        renderer.domElement.setPointerCapture(event.pointerId);
        event.preventDefault();
        return;
      }

      if (selectedHandleRef.current) {
        selectedHandleRef.current.scale.setScalar(1);
        selectedHandleRef.current.material.emissiveIntensity = 0.2;
        selectedHandleRef.current = null;
        hoveredHandleRef.current = null;
        setActiveJointLabel('');
      }
      pointerStatesRef.current.set(event.pointerId, {
        x: event.clientX,
        y: event.clientY,
      });
      renderer.domElement.setPointerCapture(event.pointerId);
      renderer.domElement.style.cursor = 'grabbing';
      event.preventDefault();
    };

    const onPointerMove = (event) => {
      const jointDrag = jointDragRef.current;
      if (jointDrag?.pointerId === event.pointerId) {
        const delta = ((jointDrag.lastY - event.clientY) + (event.clientX - jointDrag.lastX)) * 0.006;
        jointDrag.lastX = event.clientX;
        jointDrag.lastY = event.clientY;
        if (delta) {
          jointDrag.moved = true;
          changeCallbackRef.current?.(jointDrag.jointName, delta);
        }
        event.preventDefault();
        return;
      }

      const previous = pointerStatesRef.current.get(event.pointerId);
      if (!previous) {
        const hoveredHandle = getJointHandleAtPointer(handles, camera, renderer.domElement, event);
        const previousHandle = hoveredHandleRef.current;
        if (previousHandle !== hoveredHandle) {
          if (previousHandle) {
            previousHandle.material.emissiveIntensity = selectedHandleRef.current === previousHandle ? 0.65 : 0.2;
          }
          if (hoveredHandle) hoveredHandle.material.emissiveIntensity = 0.55;
          hoveredHandleRef.current = hoveredHandle;
        }
        setActiveJointLabel(
          hoveredHandle?.userData.label || selectedHandleRef.current?.userData.label || '',
        );
        renderer.domElement.style.cursor = hoveredHandle ? 'pointer' : 'grab';
        return;
      }
      const deltaX = event.clientX - previous.x;
      const deltaY = event.clientY - previous.y;
      pointerStatesRef.current.set(event.pointerId, { x: event.clientX, y: event.clientY });
      view.yaw -= deltaX * 0.008;
      view.pitch = THREE.MathUtils.clamp(view.pitch + deltaY * 0.008, -Math.PI + 0.08, Math.PI - 0.08);
      updateCamera();
      event.preventDefault();
    };

    const onPointerUp = (event) => {
      const jointDrag = jointDragRef.current;
      if (jointDrag?.pointerId === event.pointerId) {
        if (jointDrag.wasSelected && !jointDrag.moved) {
          jointDrag.handle.scale.setScalar(1);
          jointDrag.handle.material.emissiveIntensity = 0.2;
          selectedHandleRef.current = null;
          setActiveJointLabel(
            hoveredHandleRef.current === jointDrag.handle
              ? ''
              : hoveredHandleRef.current?.userData.label || '',
          );
        } else {
          jointDrag.handle.material.emissiveIntensity = hoveredHandleRef.current === jointDrag.handle
            ? 0.85
            : 0.65;
        }
        jointDragRef.current = null;
      }
      pointerStatesRef.current.delete(event.pointerId);
      renderer.domElement.style.cursor = hoveredHandleRef.current ? 'pointer' : 'grab';
    };

    const onWheel = (event) => {
      event.preventDefault();
      view.distance = THREE.MathUtils.clamp(
        view.distance * Math.exp(event.deltaY * 0.001),
        1.2,
        6,
      );
      updateCamera();
    };

    renderer.domElement.addEventListener('pointerdown', onPointerDown);
    renderer.domElement.addEventListener('pointermove', onPointerMove);
    renderer.domElement.addEventListener('pointerup', onPointerUp);
    renderer.domElement.addEventListener('pointercancel', onPointerUp);
    renderer.domElement.addEventListener('lostpointercapture', onPointerUp);
    renderer.domElement.addEventListener('wheel', onWheel, { passive: false });

    loadG1MeshRig({
      modelPath: G1_ARM_PREVIEW_MODEL_PATH,
      meshPath: G1_ARM_PREVIEW_MESH_PATH,
      meshBodyNames: [...VISIBLE_UPPER_BODY_LINKS].filter(
        (name) => name !== 'pelvis' && name !== 'head_link',
      ),
    }).then((loaded) => {
      if (disposed) {
        loaded.robot.traverse((object) => {
          object.geometry?.dispose();
          if (Array.isArray(object.material)) object.material.forEach((item) => item.dispose());
          else object.material?.dispose();
        });
        return;
      }
      robot = loaded.robot;
      joints = loaded.joints;
      robot.rotation.y = 0;
      robot.traverse((object) => {
        if (object.name.endsWith('_link') && !VISIBLE_UPPER_BODY_LINKS.has(object.name)) {
          object.visible = false;
        }
      });
      applyArmPose(joints, targetsRef.current.targets, targetsRef.current.waistYaw);
      addStationaryWaistReference(joints[WAIST_YAW_JOINT_NAME]);
      handles = addJointHandles(joints);
      scene.add(robot);
      fitCamera(robot);
    }).catch((error) => {
      console.error('The G1 upper-body mesh could not be loaded.', error);
      if (mount.isConnected) setRenderError('3D preview unavailable: the G1 model could not be loaded.');
    });

    const animate = () => {
      if (disposed) return;
      if (robot) {
        applyArmPose(joints, targetsRef.current.targets, targetsRef.current.waistYaw);
        robot.updateWorldMatrix(true, true);
      }
      renderer.render(scene, camera);
      animationFrame = requestAnimationFrame(animate);
    };
    animationFrame = requestAnimationFrame(animate);

    return () => {
      disposed = true;
      cancelAnimationFrame(animationFrame);
      resizeObserver.disconnect();
      renderer.domElement.removeEventListener('pointerdown', onPointerDown);
      renderer.domElement.removeEventListener('pointermove', onPointerMove);
      renderer.domElement.removeEventListener('pointerup', onPointerUp);
      renderer.domElement.removeEventListener('pointercancel', onPointerUp);
      renderer.domElement.removeEventListener('lostpointercapture', onPointerUp);
      renderer.domElement.removeEventListener('wheel', onWheel);
      if (robot) {
        scene.remove(robot);
        robot.traverse((object) => {
          object.geometry?.dispose();
          if (Array.isArray(object.material)) object.material.forEach((item) => item.dispose());
          else object.material?.dispose();
        });
      }
      renderer.dispose();
      if (renderer.domElement.parentNode === mount) mount.removeChild(renderer.domElement);
    };
  }, []);

  const resetView = () => {
    Object.assign(viewRef.current, initialViewRef.current);
    const camera = cameraRef.current;
    if (!camera) return;
    const { yaw, pitch, distance } = viewRef.current;
    const { targetX, targetY, targetZ } = viewRef.current;
    camera.position.set(
      targetX + Math.sin(yaw) * Math.cos(pitch) * distance,
      targetY + Math.sin(pitch) * distance,
      targetZ + Math.cos(yaw) * Math.cos(pitch) * distance,
    );
    camera.lookAt(targetX, targetY, targetZ);
  };

  const zoom = (factor) => {
    const view = viewRef.current;
    view.distance = THREE.MathUtils.clamp(view.distance * factor, 1.2, 6);
    const camera = cameraRef.current;
    if (!camera) return;
    camera.position.set(
      view.targetX + Math.sin(view.yaw) * Math.cos(view.pitch) * view.distance,
      view.targetY + Math.sin(view.pitch) * view.distance,
      view.targetZ + Math.cos(view.yaw) * Math.cos(view.pitch) * view.distance,
    );
    camera.lookAt(view.targetX, view.targetY, view.targetZ);
  };

  return (
    <div
      ref={mountRef}
      className="absolute inset-0 overflow-hidden rounded-xl bg-[radial-gradient(ellipse_at_50%_42%,#ffffff_0%,#e8eef5_100%)]"
      aria-label="Interactive G1 upper body arm motion preview"
    >
      {activeJointLabel && (
        <div className="pointer-events-none absolute left-1/2 top-3 z-10 -translate-x-1/2 rounded-full border border-white/80 bg-slate-950/85 px-3 py-1.5 text-xs font-semibold tracking-wide text-white shadow-lg">
          {activeJointLabel}
        </div>
      )}
      {renderError && (
        <div role="alert" className="pointer-events-none absolute inset-0 z-20 flex items-center justify-center bg-slate-100/95 p-6 text-center text-sm text-slate-700">
          {renderError}
        </div>
      )}
      <div data-testid="arm-preview-legend" className="pointer-events-none absolute left-3 right-[9.5rem] top-3 z-10 flex flex-wrap items-center gap-x-3 gap-y-1 rounded-xl border border-slate-300/80 bg-white/85 px-3 py-2 text-xs font-medium text-slate-700 shadow-sm backdrop-blur-sm">
        <span>Drag a joint marker to pose</span>
        <span className="flex items-center gap-1"><span className="h-2.5 w-2.5 rounded-full bg-sky-600" /> Left arm</span>
        <span className="flex items-center gap-1"><span className="h-2.5 w-2.5 rounded-full bg-pink-600" /> Right arm</span>
        <span className="flex items-center gap-1"><span className="h-2.5 w-2.5 rounded-full bg-amber-500" /> Waist yaw</span>
        <span className="flex items-center gap-1"><span className="h-2.5 w-2.5 rounded-full bg-cyan-500" /> Fixed base</span>
        <span>Drag empty space to orbit 360°</span>
      </div>
      <div role="group" aria-label="Arm preview camera controls" className="absolute right-3 top-3 z-10 flex items-center gap-1 rounded-lg border border-slate-300/80 bg-white/85 p-1 shadow-sm backdrop-blur-sm">
        <button type="button" aria-label="Zoom out" title="Zoom out" onClick={() => zoom(1.12)} className="flex h-9 w-9 items-center justify-center rounded-md text-slate-700 hover:bg-slate-100">
          <Minus size={16} />
        </button>
        <button type="button" aria-label="Zoom in" title="Zoom in" onClick={() => zoom(0.89)} className="flex h-9 w-9 items-center justify-center rounded-md text-slate-700 hover:bg-slate-100">
          <Plus size={16} />
        </button>
        <button type="button" aria-label="Reset camera view" title="Reset front view" onClick={resetView} className="flex h-9 w-9 items-center justify-center rounded-md text-slate-700 hover:bg-slate-100">
          <RotateCcw size={15} />
        </button>
      </div>
    </div>
  );
}
