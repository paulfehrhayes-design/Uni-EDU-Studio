export const DEFAULT_CAMERA_YAW = 0;
export const DEFAULT_CAMERA_PITCH = 0.68;
export const DEFAULT_CAMERA_DISTANCE = 9.5;
export const DEFAULT_CAMERA_TARGET_HEIGHT = 0.8;

export function getCameraTargetFromBounds(bounds, position) {
  return {
    x: (bounds.min.x + bounds.max.x) / 2 - position.x,
    y: (bounds.min.y + bounds.max.y) / 2 - position.y,
    z: (bounds.min.z + bounds.max.z) / 2 - position.z,
  };
}

export function getCameraPanDirection(key) {
  switch (key.toLowerCase()) {
    case 'arrowleft':
    case 'a':
      return [-1, 0];
    case 'arrowright':
    case 'd':
      return [1, 0];
    case 'arrowup':
    case 'w':
      return [0, 1];
    case 'arrowdown':
    case 's':
      return [0, -1];
    default:
      return null;
  }
}

export function getCameraPanTargetOffset(horizontal, vertical, step) {
  return {
    horizontal: horizontal * step,
    forward: -vertical * step,
  };
}
