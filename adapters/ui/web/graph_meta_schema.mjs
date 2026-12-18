/* 图规格与出图格式元数据单一真源（b-1149 阶段三后端单 A）。
 * 前端可直接 import；后端 adapters/analysis/graph_meta.py 从同一文件解析 JSON 主体。
 * 对象主体是严格 JSON（便于 Python 直接 json.loads），不要写 JS 语法糖。
 *
 * 口径：只把已核字段标 verified:true；未核字段/名字/默认值一律 verified:false +
 * approx:true（经验近似，不是官方确认）。
 */
export const GRAPH_META_SCHEMA = {
  "version": 1,
  "spec_schema": "toxlib.graph/1",
  "notes": {
    "verified": "字段/枚举有已核依据。",
    "approx": "经验近似：命名、默认值或几何细节未经官方确认。",
    "families_verified_order": ["xy", "column", "grouped", "contingency", "survival", "parts_of_whole", "multiple_variables", "nested"],
    "merge_precedence": [
      "schema_defaults",
      "legacy_params",
      "spec.format.global",
      "spec.format.datasets[dataset]"
    ]
  },
  "families": {
    "xy": {
      "label_code": "graph.family.xy",
      "verified": true,
      "data_shape": "two_numeric_variables",
      "verified_fields": [
        "appearance: Mean and Error / Mean only / Median only / Median and Error / Each Replicate",
        "error_bar.type: SD / SEM / 95% CI / range",
        "show_symbols / show_bars_or_spikes / show_error_bars / show_area_fill / show_connecting_line",
        "plot_on_y_axis: left / right",
        "legend.show",
        "graph_settings.missing_points / line_of_identity",
        "data_sets_on_graph.order / nudging"
      ],
      "subtypes": {
        "points": {
          "label_code": "graph.subtype.xy.points",
          "verified": false,
          "approx": true,
          "plots": {
            "points_only": {"label": "Points only", "verified": false, "approx": true},
            "points_and_connecting_lines": {"label": "Points and connecting lines", "verified": false, "approx": true}
          }
        }
      },
      "plots": {
        "points_and_connecting_lines": {
          "label": "Points and connecting lines",
          "verified": false,
          "approx": true,
          "renderer_key": "line_chart"
        }
      }
    },
    "column": {
      "label_code": "graph.family.column",
      "verified": true,
      "data_shape": "one_categorical_plus_replicates",
      "verified_fields": [
        "tabs: Individual values | Box and violin | Mean/median & error",
        "before_after.plot: Symbols & lines",
        "floating_bars.plot: Line at median",
        "error_bar.type: SD / SEM / 95% CI / range",
        "box_and_whiskers: 7 ways not enumerated (unverified names)",
        "data_set_spacing: percent of normal spacing",
        "legend.show / revert_to_column_titles"
      ],
      "subtypes": {
        "individual_values": {
          "label_code": "graph.subtype.column.individual_values",
          "verified": true,
          "plots": {
            "before_after": {"label": "Symbols & lines", "verified": true, "renderer_key": "grouped_bar"},
            "scatter_dot": {"label": "Scatter dot", "verified": false, "approx": true, "renderer_key": "grouped_bar"},
            "aligned_dot": {"label": "Aligned dot", "verified": false, "approx": true, "renderer_key": "grouped_bar"}
          }
        },
        "box_and_violin": {
          "label_code": "graph.subtype.column.box_and_violin",
          "verified": true,
          "plots": {
            "box_and_whiskers": {"label": "Box and whiskers", "verified": false, "approx": true, "renderer_key": "boxplot"}
          }
        },
        "mean_median_error": {
          "label_code": "graph.subtype.column.mean_median_error",
          "verified": true,
          "plots": {
            "bar_with_error_bars": {"label": "Bar with error bars", "verified": false, "approx": true, "renderer_key": "grouped_bar"},
            "floating_bars_min_max": {
              "label": "Floating bars (min to max)",
              "plot_label": "Line at median",
              "verified": true,
              "renderer_key": "grouped_bar"
            }
          }
        }
      },
      "plots": {
        "box_and_whiskers": {"label": "Box and whiskers", "verified": false, "approx": true, "renderer_key": "boxplot"},
        "bar_with_error_bars": {"label": "Bar with error bars", "verified": false, "approx": true, "renderer_key": "grouped_bar"},
        "before_after": {"label": "Symbols & lines", "verified": true, "renderer_key": "grouped_bar"},
        "floating_bars_min_max": {"label": "Floating bars (min to max)", "verified": true, "renderer_key": "grouped_bar"}
      }
    },
    "grouped": {
      "label_code": "graph.family.grouped",
      "verified": true,
      "data_shape": "two_categorical_variables",
      "verified_fields": [
        "style: scatter dot / aligned dot / before-after / column or bar / box-and-whiskers / floating bar (min–max)",
        "error_bar.type: SD / SEM / 95% CI / range",
        "data_sets_on_graph: interleaved / stacked / grouped / superimposed",
        "graph_settings: direction / baseline / hide baseline / spacing / legend key shape"
      ],
      "subtypes": {},
      "plots": {},
      "unverified": "子类型页签与 Plot 全量选项/默认值未核（经验近似）。"
    },
    "contingency": {
      "label_code": "graph.family.contingency",
      "verified": true,
      "data_shape": "two_categorical_variables",
      "verified_fields": [
        "format_graph dialog grouped with Grouped family",
        "x number format: column titles / row titles / row numbers"
      ],
      "subtypes": {},
      "plots": {},
      "unverified": "子类型页签与 Plot 全量选项/默认值未核（经验近似）。"
    },
    "survival": {
      "label_code": "graph.family.survival",
      "verified": true,
      "data_shape": "time_to_event",
      "verified_fields": [
        "show symbols: censored only or all points",
        "error bars: upper / lower / both depending on creation options",
        "show connecting line / show area fill / plot on which Y axis / legend"
      ],
      "subtypes": {},
      "plots": {},
      "unverified": "子类型页签与 Plot 全量选项/默认值未核（经验近似）。"
    },
    "parts_of_whole": {
      "label_code": "graph.family.parts_of_whole",
      "verified": true,
      "data_shape": "composition",
      "verified_fields": [
        "graph type icons: pie / donut / slice / dot plot (fifth icon unverified)",
        "borders outer/inner, titles total prefix/suffix, order standard/reverse, size",
        "no axes"
      ],
      "subtypes": {},
      "plots": {},
      "unverified": "第 5 个图型图标与全量默认值未核（经验近似）。"
    },
    "multiple_variables": {
      "label_code": "graph.family.multiple_variables",
      "verified": true,
      "data_shape": "multivariate",
      "verified_fields": [
        "Graph Inspector component headings only",
        "format graph controls and defaults unverified"
      ],
      "subtypes": {},
      "plots": {},
      "unverified": "组件控件与默认值均未核（经验近似/占位）。"
    },
    "nested": {
      "label_code": "graph.family.nested",
      "verified": true,
      "data_shape": "hierarchical_categorical",
      "verified_fields": [
        "per dataset: scatter / aligned scatter / before-after / symbol at mean / bar / box-whisker / violin",
        "global setting applies to all datasets"
      ],
      "subtypes": {},
      "plots": {},
      "unverified": "子类型页签与 Plot 全量选项/默认值未核（经验近似）。"
    }
  },
  "legacy_aliases": {
    "grouped_bar": {
      "family": "column",
      "subtype": "mean_median_error",
      "plot": "bar_with_error_bars",
      "params_map": {
        "title": "format.global.title",
        "ylabel": "format.global.ylabel"
      }
    },
    "boxplot": {
      "family": "column",
      "subtype": "box_and_violin",
      "plot": "box_and_whiskers",
      "params_map": {
        "overlay_points": "format.global.box.overlay",
        "show_outliers": "format.global.box.show_outliers",
        "title": "format.global.title",
        "ylabel": "format.global.ylabel"
      }
    },
    "line_chart": {
      "family": "xy",
      "subtype": "points",
      "plot": "points_and_connecting_lines",
      "params_map": {
        "x": "data.x",
        "error": "format.global.error_bar.type",
        "overlay_points": "format.global.symbol.overlay",
        "title": "format.global.title",
        "ylabel": "format.global.ylabel"
      }
    },
    "dose_response": {
      "family": "xy",
      "subtype": "points",
      "plot": "points_and_connecting_lines",
      "params_map": {
        "title": "format.global.title",
        "ylim": "axes.y_left.auto_range"
      }
    },
    "probit": {
      "family": "xy",
      "subtype": "points",
      "plot": "points_and_connecting_lines",
      "params_map": {
        "title": "format.global.title"
      }
    },
    "relative_expression": {
      "family": "column",
      "subtype": "mean_median_error",
      "plot": "bar_with_error_bars",
      "params_map": {"title": "format.global.title", "ylabel": "format.global.ylabel"}
    },
    "melt_curves": {
      "family": "xy",
      "subtype": "points",
      "plot": "points_and_connecting_lines",
      "params_map": {"title": "format.global.title", "xlabel": "format.global.xlabel", "ylabel": "format.global.ylabel"}
    },
    "amplification_curves": {
      "family": "xy",
      "subtype": "points",
      "plot": "points_and_connecting_lines",
      "params_map": {"title": "format.global.title", "xlabel": "format.global.xlabel", "ylabel": "format.global.ylabel"}
    }
  },
  "format": {
    "verified": false,
    "approx": true,
    "note": "字段名与默认值为经验近似（官方对话框默认值未核）；结构覆盖已核的 XY/Column/Grouped 主要外观项。",
    "fields": {
      "palette": {"type": "string_list"},
      "title": {"type": "string"},
      "ylabel": {"type": "string"},
      "xlabel": {"type": "string"},
      "font_size": {"type": "number"},
      "title_size": {"type": "number"},
      "error_bar": {
        "type": "object",
        "props": {
          "type": {"type": "enum", "values": ["sd", "sem", "ci95", "range", "none"]},
          "capsize": {"type": "number"},
          "linewidth": {"type": "number"},
          "color": {"type": "string"}
        }
      },
      "symbol": {
        "type": "object",
        "props": {
          "shape": {"type": "string"},
          "size": {"type": "number"},
          "color": {"type": "string"},
          "alpha": {"type": "number"},
          "overlay": {"type": "bool"}
        }
      },
      "bar": {
        "type": "object",
        "props": {
          "color": {"type": "string"},
          "edgecolor": {"type": "string"},
          "linewidth": {"type": "number"},
          "alpha": {"type": "number"},
          "width": {"type": "number"}
        }
      },
      "box": {
        "type": "object",
        "props": {
          "facecolor": {"type": "string"},
          "alpha": {"type": "number"},
          "linewidth": {"type": "number"},
          "show_outliers": {"type": "bool"},
          "outlier_size": {"type": "number"},
          "overlay": {"type": "bool"}
        }
      },
      "line": {
        "type": "object",
        "props": {
          "width": {"type": "number"},
          "style": {"type": "enum", "values": ["solid", "dashed", "dotted", "dashdot"]},
          "marker_size": {"type": "number"},
          "color": {"type": "string"},
          "connect": {"type": "enum", "values": ["straight", "staircase"]}
        }
      },
      "grid": {
        "type": "object",
        "props": {
          "show_y": {"type": "bool"},
          "show_x": {"type": "bool"},
          "color": {"type": "string"},
          "linewidth": {"type": "number"}
        }
      },
      "legend": {
        "type": "object",
        "props": {
          "show": {"type": "bool"},
          "font_size": {"type": "number"}
        }
      },
      "axes_spines": {
        "type": "object",
        "props": {
          "top": {"type": "bool"},
          "right": {"type": "bool"}
        }
      }
    },
    "defaults": {
      "verified": false,
      "approx": true,
      "values": {
        "error_bar": {"type": "sd", "capsize": 4, "linewidth": 0.9},
        "symbol": {"size": 18, "alpha": 0.55},
        "box": {"alpha": 0.72, "show_outliers": true, "outlier_size": 3},
        "line": {"width": 1.5, "style": "solid", "marker_size": 4.5},
        "grid": {"show_y": true, "color": "#DDDDDD", "linewidth": 0.6}
      }
    }
  },
  "axes": {
    "verified": true,
    "tabs": [
      {"tab": "frame_and_origin", "verified": true},
      {"tab": "x_axis", "verified": true},
      {"tab": "left_y_axis", "verified": true},
      {"tab": "right_y_axis", "verified": true},
      {"tab": "titles_and_fonts", "verified": true}
    ],
    "note": "页签与字段名来自已核对话框；默认数值多为经验近似（official defaults unverified）。",
    "defaults": {
      "verified": false,
      "approx": true,
      "values": {
        "x": {"scale": "linear", "auto_range": true, "number_format": "decimal"},
        "y_left": {"scale": "linear", "auto_range": true, "number_format": "decimal"},
        "y_right": {"enabled": false},
        "frame": {"origin": "auto", "shape": "wide", "frame_style": "none", "hide_axes": "none", "show_scale_bar": false},
        "titles": {
          "x": {"show": true, "rotation": "horizontal"},
          "y_left": {"show": true, "location": "left_centered", "rotation": "vertical_up"}
        }
      }
    },
    "fields": {
      "x": {
        "type": "object",
        "props": {
          "scale": {"type": "enum", "values": ["linear", "log"]},
          "auto_range": {"type": "bool"},
          "min": {"type": "number"},
          "max": {"type": "number"},
          "major_interval": {"type": "number"},
          "minor_intervals": {"type": "number"},
          "minor_log": {"type": "bool"},
          "number_format": {"type": "enum", "values": ["decimal", "scientific", "power_of_10", "antilog", "row_titles", "column_titles", "row_numbers", "elapsed_time", "date"]},
          "decimals": {"type": "number"},
          "prefix": {"type": "string"},
          "suffix": {"type": "string"},
          "thousands": {"type": "string"},
          "period": {"type": "string"},
          "tick_direction": {"type": "enum", "values": ["out", "in", "inout", "none"]},
          "tick_length": {"type": "enum", "values": ["short", "normal", "long"]},
          "label_angle": {"type": "number"},
          "show_ticks": {"type": "bool"},
          "grid": {"type": "bool"},
          "title": {"type": "object", "props": {
            "show": {"type": "bool"},
            "text": {"type": "string"},
            "rotation": {"type": "enum", "values": ["horizontal", "vertical_up", "vertical_down"]},
            "fontsize": {"type": "number"},
            "location": {"type": "string"}
          }}
        }
      },
      "y_left": {
        "type": "object",
        "props": {
          "scale": {"type": "enum", "values": ["linear", "log"]},
          "auto_range": {"type": "bool"},
          "min": {"type": "number"},
          "max": {"type": "number"},
          "major_interval": {"type": "number"},
          "minor_intervals": {"type": "number"},
          "minor_log": {"type": "bool"},
          "number_format": {"type": "enum", "values": ["decimal", "scientific", "power_of_10", "antilog"]},
          "decimals": {"type": "number"},
          "prefix": {"type": "string"},
          "suffix": {"type": "string"},
          "thousands": {"type": "string"},
          "period": {"type": "string"},
          "tick_direction": {"type": "enum", "values": ["out", "in", "inout", "none"]},
          "tick_length": {"type": "enum", "values": ["short", "normal", "long"]},
          "show_ticks": {"type": "bool"},
          "grid": {"type": "bool"},
          "title": {"type": "object", "props": {
            "show": {"type": "bool"},
            "text": {"type": "string"},
            "rotation": {"type": "enum", "values": ["horizontal", "vertical_up", "vertical_down"]},
            "fontsize": {"type": "number"},
            "location": {"type": "enum", "values": ["left_centered", "above_center", "above_right"]}
          }}
        }
      },
      "y_right": {
        "type": "object",
        "props": {
          "enabled": {"type": "bool"},
          "gaps_direction": {"type": "enum", "values": ["no_right_axis", "standard", "reverse", "two_segments", "three_segments"]},
          "scale": {"type": "enum", "values": ["linear", "log"]},
          "auto_range": {"type": "bool"},
          "min": {"type": "number"},
          "max": {"type": "number"},
          "major_interval": {"type": "number"},
          "number_format": {"type": "enum", "values": ["decimal", "scientific", "power_of_10", "antilog"]},
          "decimals": {"type": "number"},
          "prefix": {"type": "string"},
          "suffix": {"type": "string"},
          "thousands": {"type": "string"},
          "tick_direction": {"type": "enum", "values": ["out", "in", "inout", "none"]},
          "show_ticks": {"type": "bool"},
          "grid": {"type": "bool"},
          "title": {"type": "object", "props": {
            "show": {"type": "bool"},
            "text": {"type": "string"},
            "rotation": {"type": "enum", "values": ["horizontal", "vertical_up", "vertical_down"]},
            "fontsize": {"type": "number"}
          }}
        }
      },
      "frame": {
        "type": "object",
        "props": {
          "origin": {"type": "enum", "values": ["auto", "manual"]},
          "origin_x": {"type": "number"},
          "origin_y": {"type": "number"},
          "shape": {"type": "enum", "values": ["wide", "square", "tall"]},
          "width": {"type": "number"},
          "height": {"type": "number"},
          "axes_thickness": {"type": "number"},
          "axes_color": {"type": "string"},
          "plot_area_color": {"type": "string"},
          "page_background": {"type": "string"},
          "frame_style": {"type": "enum", "values": ["none", "axis", "box"]},
          "hide_axes": {"type": "enum", "values": ["none", "hide_x", "hide_y", "hide_both"]},
          "show_scale_bar": {"type": "bool"},
          "major_grid": {"type": "object", "props": {
            "show": {"type": "bool"},
            "color": {"type": "string"},
            "linewidth": {"type": "number"}
          }}
        }
      },
      "titles": {
        "type": "object",
        "props": {
          "x": {"type": "object", "props": {
            "show": {"type": "bool"}, "text": {"type": "string"},
            "rotation": {"type": "enum", "values": ["horizontal", "vertical_up", "vertical_down"]},
            "fontsize": {"type": "number"}
          }},
          "y_left": {"type": "object", "props": {
            "show": {"type": "bool"}, "text": {"type": "string"},
            "rotation": {"type": "enum", "values": ["horizontal", "vertical_up", "vertical_down"]},
            "fontsize": {"type": "number"},
            "location": {"type": "enum", "values": ["left_centered", "above_center", "above_right"]}
          }},
          "y_right": {"type": "object", "props": {
            "show": {"type": "bool"}, "text": {"type": "string"},
            "rotation": {"type": "enum", "values": ["horizontal", "vertical_up", "vertical_down"]},
            "fontsize": {"type": "number"}
          }},
          "graph": {"type": "object", "props": {
            "show": {"type": "bool"}, "text": {"type": "string"},
            "fontsize": {"type": "number"}
          }}
        }
      }
    }
  },
  "pairwise": {
    "verified": true,
    "note": "控件名来自已核 Format Pairwise 对话框；3 种 bracket 的官方名称未核，这里用经验近似名（full_bracket / capped_bracket / center_tick）。",
    "defaults": {
      "display": "stars",
      "prefix": "",
      "threshold_mode": "all",
      "threshold": 0.05,
      "bracket_style": "full_bracket",
      "thickness": 1.0,
      "color": "#222222",
      "style": "solid",
      "label_direction": "auto",
      "label_font_size": 10,
      "asterisk_size": 10,
      "distance_cm": 0.15
    },
    "fields": {
      "display": {"type": "enum", "values": ["stars", "numeric"], "verified": true},
      "prefix": {"type": "string", "verified": true},
      "threshold_mode": {"type": "enum", "values": ["all", "le"], "verified": true},
      "threshold": {"type": "number", "min": 0, "max": 1, "verified": true},
      "bracket_style": {
        "type": "enum",
        "values": ["full_bracket", "capped_bracket", "center_tick"],
        "verified": false,
        "approx": true,
        "labels": {
          "full_bracket": "完整括号（顶梁+两竖脚落到柱顶）",
          "capped_bracket": "顶梁+两端短竖脚（悬空）",
          "center_tick": "水平横线+中央短竖标记"
        }
      },
      "thickness": {"type": "number", "verified": true},
      "color": {"type": "string", "verified": true},
      "style": {"type": "enum", "values": ["solid", "dashed", "dotted"], "verified": true},
      "label_direction": {"type": "enum", "values": ["auto", "horizontal", "vertical_up", "vertical_down"], "verified": true},
      "label_font_size": {"type": "number", "verified": false, "approx": true},
      "asterisk_size": {"type": "number", "verified": true},
      "distance_cm": {"type": "number", "min": 0, "verified": true},
      "comparisons": {"type": "any", "verified": true}
    }
  },
  "cld": {
    "verified": true,
    "note": "Format CLD 字段来自已核官方正文；字母分配/排序算法未核，semantic 排序为自研经验近似。",
    "defaults": {
      "location": "above",
      "direction": "horizontal",
      "identifier": "upper",
      "auto_size": true,
      "order": "legacy"
    },
    "fields": {
      "location": {"type": "enum", "values": ["above", "outside"], "verified": true},
      "direction": {"type": "enum", "values": ["horizontal", "vertical_up", "vertical_down", "stacked"], "verified": true},
      "identifier": {"type": "enum", "values": ["upper", "lower", "numbers"], "verified": true},
      "font_size": {"type": "number", "verified": true},
      "auto_size": {"type": "bool", "verified": true},
      "color": {"type": "string", "verified": true},
      "label_font": {"type": "string", "verified": true},
      "order": {"type": "enum", "values": ["legacy", "semantic"], "verified": false, "approx": true},
      "label_formatting": {"type": "string", "verified": true}
    }
  },
  "auto_graphs": {
    "verified": false,
    "approx": true,
    "note": "自动建图清单官方仅举回归残差图与 ANOVA 差异 CI 图两例；本实现为 opt-in 经验近似子集。",
    "keys": ["residual_plot", "qq_plot", "difference_ci", "regression_residuals"],
    "default": false
  }
};
