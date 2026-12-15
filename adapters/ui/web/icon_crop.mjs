/* 应用图标裁剪纯函数（b-1033）：1:1 取景框、平移 / 缩放与导出源矩形。
 * 无 DOM 依赖、无第三方库；可 node --test tests/ui/icon_crop.test.mjs。 */

export const MIN_ZOOM = 1;
export const MAX_ZOOM = 4;
export const OUTPUT_SIZE = 1024;
export const PREVIEW_SIZE = 64;
export const ICO_SIZES = [16, 32, 48, 64, 128, 256];

export function clampZoom(zoom) {
  const value = Number(zoom);
  if (!Number.isFinite(value)) return MIN_ZOOM;
  return Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, value));
}

/** cover 基准缩放：图片任意缩放等级都铺满正方形舞台，不露白边。 */
export function baseScale(stage, width, height) {
  if (!(stage > 0) || !(width > 0) || !(height > 0)) return 0;
  return Math.max(stage / width, stage / height);
}

export function displaySize(stage, width, height, zoom) {
  const scale = baseScale(stage, width, height) * clampZoom(zoom);
  return { width: width * scale, height: height * scale };
}

export function clampTranslation(tx, ty, stage, width, height, zoom) {
  const disp = displaySize(stage, width, height, zoom);
  const maxX = Math.max(0, (disp.width - stage) / 2);
  const maxY = Math.max(0, (disp.height - stage) / 2);
  const clamp = (value, limit) => {
    const clamped = Math.min(limit, Math.max(-limit, Number(value) || 0));
    return clamped === 0 ? 0 : clamped; // 不产生 -0
  };
  return { tx: clamp(tx, maxX), ty: clamp(ty, maxY) };
}

export function initialState() {
  return { zoom: MIN_ZOOM, tx: 0, ty: 0 };
}

export function moveBy(state, dx, dy, stage, width, height) {
  const next = clampTranslation(
    (Number(state.tx) || 0) + dx,
    (Number(state.ty) || 0) + dy,
    stage,
    width,
    height,
    state.zoom,
  );
  return { zoom: clampZoom(state.zoom), tx: next.tx, ty: next.ty };
}

/** 以舞台中心为锚点缩放：位移按缩放比同步放大，再按新边界夹紧。 */
export function applyZoom(state, zoom, stage, width, height) {
  const oldZoom = clampZoom(state.zoom);
  const nextZoom = clampZoom(zoom);
  const ratio = oldZoom > 0 ? nextZoom / oldZoom : 1;
  const next = clampTranslation(
    (Number(state.tx) || 0) * ratio,
    (Number(state.ty) || 0) * ratio,
    stage,
    width,
    height,
    nextZoom,
  );
  return { zoom: nextZoom, tx: next.tx, ty: next.ty };
}

/** 取景框反算原图源矩形（正方形），用于预览与 1024 导出。 */
export function sourceRect(stage, width, height, zoom, tx, ty) {
  const scale = baseScale(stage, width, height) * clampZoom(zoom);
  if (!(scale > 0)) return { sx: 0, sy: 0, sw: 0, sh: 0 };
  const span = Math.min(stage / scale, width, height);
  const rawX = (width - span) / 2 - (Number(tx) || 0) / scale;
  const rawY = (height - span) / 2 - (Number(ty) || 0) / scale;
  const sx = Math.min(width - span, Math.max(0, rawX));
  const sy = Math.min(height - span, Math.max(0, rawY));
  return { sx, sy, sw: span, sh: span };
}
