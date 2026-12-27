/* 应用图标裁剪纯函数（b-1033）：1:1 取景框、平移 / 缩放与导出源矩形。
 * 无 DOM 依赖、无第三方库；可 node --test tests/ui/icon_crop.test.mjs。 */

export const MIN_ZOOM = 1;
export const MAX_ZOOM = 4;
export const OUTPUT_SIZE = 1024;
export const PREVIEW_SIZE = 64;
export const ICO_SIZES = [16, 32, 48, 64, 128, 256];

/* b-1532：导出时烘焙透明圆角（对齐 make_appicon.py 的 Apple HIG 网格：
 * 1024 画布内 824 形状居中、圆角 185；四角透明）。 */
export const ICON_SHAPE = 824;
export const ICON_RADIUS = 185;
export const ICON_INSET = (OUTPUT_SIZE - ICON_SHAPE) / 2;

/** 按画布尺寸等比换算的形状矩形（x/y/width/height/radius）。 */
export function iconShapeRect(size) {
  const scale = (Number(size) || 0) / OUTPUT_SIZE;
  return {
    x: ICON_INSET * scale,
    y: ICON_INSET * scale,
    width: ICON_SHAPE * scale,
    height: ICON_SHAPE * scale,
    radius: ICON_RADIUS * scale,
  };
}

/** 在 2D 上下文上构造圆角矩形路径（不依赖 roundRect，老 WebView 也可用）。 */
export function roundedRectPath(ctx, x, y, width, height, radius) {
  const r = Math.max(0, Math.min(Number(radius) || 0, width / 2, height / 2));
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.lineTo(x + width - r, y);
  ctx.arcTo(x + width, y, x + width, y + r, r);
  ctx.lineTo(x + width, y + height - r);
  ctx.arcTo(x + width, y + height, x + width - r, y + height, r);
  ctx.lineTo(x + r, y + height);
  ctx.arcTo(x, y + height, x, y + height - r, r);
  ctx.lineTo(x, y + r);
  ctx.arcTo(x, y, x + r, y, r);
  ctx.closePath();
}

/** 纯几何判定：点 (x, y) 是否落在图标圆角形状内（测试与裁剪用）。 */
export function iconShapeContains(x, y, size = OUTPUT_SIZE) {
  const shape = iconShapeRect(size);
  const cx = shape.x + shape.width / 2;
  const cy = shape.y + shape.height / 2;
  const halfW = shape.width / 2;
  const halfH = shape.height / 2;
  const dx = Math.abs(Number(x) - cx) - (halfW - shape.radius);
  const dy = Math.abs(Number(y) - cy) - (halfH - shape.radius);
  if (dx > shape.radius || dy > shape.radius) return false;
  const outside = Math.hypot(Math.max(dx, 0), Math.max(dy, 0));
  if (dx > 0 && dy > 0) return outside <= shape.radius;
  return Math.abs(Number(x) - cx) <= halfW && Math.abs(Number(y) - cy) <= halfH;
}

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
