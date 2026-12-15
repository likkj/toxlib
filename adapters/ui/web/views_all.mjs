/* 内置视图清单（b-522）：import 即全部自注册；同时转发注册表 API。
 * 新增内置视图只需在此加一行 import；插件视图由 P6 走动态加载。
 */
import './view_welcome.mjs';
import './view_board.mjs';
import './view_overview.mjs';
import './view_project.mjs';
import './view_design.mjs';
import './view_run.mjs';
import './view_reagent.mjs';
import './view_reagents.mjs';
import './view_records.mjs';
import './view_analysis.mjs';
import './view_analysis_result.mjs';
import './view_assets.mjs';
import './view_trash.mjs';
import './view_reference.mjs';
import './view_entities.mjs';
import './view_solution.mjs';
import './view_exposure.mjs';
import './view_exposure_register.mjs';
import './view_exposure_convert.mjs';
import './view_exposure_reference.mjs';
import './view_acute.mjs';
import './view_qpcr.mjs';
import './view_rna.mjs';
import './view_settings.mjs';
import './view_empty.mjs';

export {
  registerView,
  hasView,
  getView,
  registeredViews,
  viewForTreeKind,
  viewForAction,
  statusCode,
  UnknownView,
} from './view_registry.mjs';
