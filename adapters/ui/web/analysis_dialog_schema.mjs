/* 声明式分析参数元数据单一真源（b-1128）。
 * 前端：analysis.js 按本对象渲染页签/控件/联动/内联说明/概要；
 * 后端：adapters/analysis/dialog_schema.py 读取同一份做参数默认值与校验。
 * 对象主体是严格 JSON（便于 Python 直接 json.loads），不要在这里写 JS 语法糖。 */
export const ANALYSIS_DIALOG_SCHEMA = {
  "version": 1,
  "defaults": {
    "p_style": "gp",
    "p_digits": 4,
    "confidence": 95
  },
  "param_keys_extra": [
    "alpha",
    "series",
    "group_by",
    "figure",
    "figure_type",
    "timeout",
    "graph_specs",
    "format_graph",
    "format_axes",
    "format_pairwise",
    "format_cld",
    "cld_sort",
    "auto_graphs"
  ],
  "methods": {
    "describe": {
      "tabs": [
        {
          "id": "design",
          "label_code": "analysis.tab.design",
          "help_code": "analysis.help.tab.design",
          "controls": [
            {
              "type": "static",
              "text_code": "analysis.l753_0",
              "static_kind": "message"
            }
          ]
        },
        {
          "id": "options",
          "label_code": "analysis.tab.options",
          "help_code": "analysis.help.tab.options",
          "controls": [
            {
              "id": "analysis-confidence",
              "key": "confidence",
              "type": "number",
              "label_code": "analysis.ctrl.confidence",
              "help_code": "analysis.help.confidence",
              "default": 95,
              "min": 50,
              "max": 99.9,
              "step": 0.1,
              "hint_code": "analysis.l1316_0",
              "glossary_codes": [
                "stats.confidence_level",
                "stats.confidence_interval"
              ]
            },
            {
              "id": "analysis-p-style",
              "key": "p_style",
              "type": "select",
              "label_code": "analysis.ctrl.p_style",
              "help_code": "analysis.help.p_style",
              "default": "gp",
              "options": [
                {
                  "value": "gp",
                  "label_code": "analysis.pstyle.gp",
                  "help_code": "analysis.help.p_gp"
                },
                {
                  "value": "apa",
                  "label_code": "analysis.pstyle.apa",
                  "help_code": "analysis.help.p_apa"
                },
                {
                  "value": "nejm",
                  "label_code": "analysis.pstyle.nejm",
                  "help_code": "analysis.help.p_nejm"
                }
              ],
              "glossary_codes": [
                "stats.p_value",
                "stats.significance_stars"
              ]
            },
            {
              "id": "analysis-p-digits",
              "key": "p_digits",
              "type": "number",
              "label_code": "analysis.ctrl.p_digits",
              "help_code": "analysis.help.p_digits",
              "default": 4,
              "min": 1,
              "max": 15,
              "step": 1
            }
          ]
        },
        {
          "id": "report",
          "label_code": "analysis.tab.report",
          "help_code": "analysis.help.tab.report",
          "controls": [
            {
              "id": "analysis-figure-type",
              "key": "figure_type",
              "type": "figure_picker",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.figure.none",
                  "help_code": "analysis.figure.none_help"
                },
                {
                  "value": "boxplot",
                  "label_code": "analysis.figure.boxplot",
                  "help_code": "analysis.figure.boxplot_help"
                },
                {
                  "value": "line_chart",
                  "label_code": "analysis.figure.line_chart",
                  "help_code": "analysis.figure.line_chart_help"
                }
              ],
              "glossary_codes": [
                "analysis.figure.boxplot",
                "analysis.figure.line_chart",
                "analysis.figure.method"
              ]
            },
            {
              "id": "analysis-figure-params",
              "key": "__figure_params__",
              "type": "figure_params",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": ""
            },
            {
              "id": "analysis-group-by",
              "key": "group_by",
              "type": "select",
              "label_code": "analysis.ctrl.group_by",
              "help_code": "analysis.help.group_by",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.opt.group_by_group",
                  "help_code": "analysis.help.group_by"
                },
                {
                  "value": "group,sample",
                  "label_code": "analysis.opt.group_by_sample",
                  "help_code": "analysis.help.group_by"
                }
              ]
            }
          ]
        }
      ],
      "glossary_codes": [],
      "param_keys": [
        "alpha",
        "confidence",
        "control",
        "equal_var",
        "figure",
        "figure_type",
        "group_by",
        "p_digits",
        "p_style",
        "series",
        "test",
        "timeout"
      ]
    },
    "t_test": {
      "tabs": [
        {
          "id": "design",
          "label_code": "analysis.tab.design",
          "help_code": "analysis.help.tab.design",
          "controls": [
            {
              "id": "analysis-design",
              "key": "design",
              "type": "select",
              "label_code": "analysis.ctrl.design",
              "help_code": "analysis.help.design",
              "default": "unpaired",
              "options_from": "analysis.opt.design",
              "values": [
                "unpaired",
                "paired"
              ],
              "option_help": {
                "unpaired": "analysis.opt.design_unpair",
                "paired": "analysis.opt.design_pair"
              },
              "glossary_codes": [
                "stats.design"
              ]
            },
            {
              "id": "analysis-distribution",
              "key": "distribution",
              "type": "select",
              "label_code": "analysis.ctrl.distribution",
              "help_code": "analysis.help.distribution",
              "default": "normal",
              "options_from": "analysis.opt.distribution",
              "values": [
                "normal",
                "lognormal",
                "nonparametric"
              ],
              "option_help": {
                "normal": "analysis.opt.dist_normal",
                "lognormal": "analysis.opt.dist_lognormal",
                "nonparametric": "analysis.opt.dist_nonparametric"
              },
              "glossary_codes": [
                "stats.distribution"
              ]
            },
            {
              "id": "analysis-test",
              "key": "test",
              "type": "select",
              "label_code": "analysis.ctrl.test",
              "help_code": "analysis.help.test",
              "default": "welch",
              "options_from": "analysis.test.t_test",
              "values": [
                "welch",
                "student",
                "paired",
                "lognormal_welch",
                "lognormal_t",
                "ratio_paired",
                "mannwhitney",
                "kolmogorov_smirnov",
                "wilcoxon"
              ],
              "option_help": {
                "student": "stats.student_t",
                "welch": "stats.welch",
                "paired": "stats.paired_t",
                "lognormal_welch": "stats.lognormal_welch_t",
                "lognormal_t": "stats.lognormal_t",
                "ratio_paired": "stats.ratio_paired_t",
                "mannwhitney": "stats.mann_whitney",
                "wilcoxon": "stats.wilcoxon",
                "kolmogorov_smirnov": "stats.kolmogorov_smirnov"
              },
              "glossary_codes": [
                "stats.welch",
                "stats.student_t",
                "stats.paired_t",
                "stats.lognormal_welch_t",
                "stats.lognormal_t",
                "stats.ratio_paired_t",
                "stats.mann_whitney",
                "stats.wilcoxon",
                "stats.kolmogorov_smirnov"
              ],
              "options_when": [
                {
                  "when": {
                    "all": [
                      {
                        "key": "design",
                        "eq": "unpaired"
                      },
                      {
                        "key": "distribution",
                        "eq": "normal"
                      }
                    ]
                  },
                  "values": [
                    "welch",
                    "student"
                  ],
                  "default": "welch"
                },
                {
                  "when": {
                    "all": [
                      {
                        "key": "design",
                        "eq": "paired"
                      },
                      {
                        "key": "distribution",
                        "eq": "normal"
                      }
                    ]
                  },
                  "values": [
                    "paired"
                  ],
                  "default": "paired"
                },
                {
                  "when": {
                    "all": [
                      {
                        "key": "design",
                        "eq": "unpaired"
                      },
                      {
                        "key": "distribution",
                        "eq": "lognormal"
                      }
                    ]
                  },
                  "values": [
                    "lognormal_welch",
                    "lognormal_t"
                  ],
                  "default": "lognormal_welch"
                },
                {
                  "when": {
                    "all": [
                      {
                        "key": "design",
                        "eq": "paired"
                      },
                      {
                        "key": "distribution",
                        "eq": "lognormal"
                      }
                    ]
                  },
                  "values": [
                    "ratio_paired"
                  ],
                  "default": "ratio_paired"
                },
                {
                  "when": {
                    "all": [
                      {
                        "key": "design",
                        "eq": "unpaired"
                      },
                      {
                        "key": "distribution",
                        "eq": "nonparametric"
                      }
                    ]
                  },
                  "values": [
                    "mannwhitney",
                    "kolmogorov_smirnov"
                  ],
                  "default": "mannwhitney"
                },
                {
                  "when": {
                    "all": [
                      {
                        "key": "design",
                        "eq": "paired"
                      },
                      {
                        "key": "distribution",
                        "eq": "nonparametric"
                      }
                    ]
                  },
                  "values": [
                    "wilcoxon"
                  ],
                  "default": "wilcoxon"
                }
              ]
            }
          ]
        },
        {
          "id": "options",
          "label_code": "analysis.tab.options",
          "help_code": "analysis.help.tab.options",
          "controls": [
            {
              "id": "analysis-confidence",
              "key": "confidence",
              "type": "number",
              "label_code": "analysis.ctrl.confidence",
              "help_code": "analysis.help.confidence",
              "default": 95,
              "min": 50,
              "max": 99.9,
              "step": 0.1,
              "hint_code": "analysis.l1316_0",
              "glossary_codes": [
                "stats.confidence_level",
                "stats.confidence_interval"
              ]
            },
            {
              "id": "analysis-p-style",
              "key": "p_style",
              "type": "select",
              "label_code": "analysis.ctrl.p_style",
              "help_code": "analysis.help.p_style",
              "default": "gp",
              "options": [
                {
                  "value": "gp",
                  "label_code": "analysis.pstyle.gp",
                  "help_code": "analysis.help.p_gp"
                },
                {
                  "value": "apa",
                  "label_code": "analysis.pstyle.apa",
                  "help_code": "analysis.help.p_apa"
                },
                {
                  "value": "nejm",
                  "label_code": "analysis.pstyle.nejm",
                  "help_code": "analysis.help.p_nejm"
                }
              ],
              "glossary_codes": [
                "stats.p_value",
                "stats.significance_stars"
              ]
            },
            {
              "id": "analysis-p-digits",
              "key": "p_digits",
              "type": "number",
              "label_code": "analysis.ctrl.p_digits",
              "help_code": "analysis.help.p_digits",
              "default": 4,
              "min": 1,
              "max": 15,
              "step": 1
            },
            {
              "id": "analysis-alternative",
              "key": "alternative",
              "type": "select",
              "label_code": "analysis.ctrl.alternative",
              "help_code": "analysis.help.alternative",
              "default": "two-sided",
              "options_from": "analysis.opt.alternative",
              "values": [
                "two-sided",
                "less",
                "greater"
              ],
              "option_help": {
                "two-sided": "analysis.opt.alt_two_sided",
                "less": "analysis.opt.alt_less",
                "greater": "analysis.opt.alt_greater"
              },
              "glossary_codes": [
                "stats.alternative",
                "stats.p_value"
              ]
            },
            {
              "id": "analysis-difference-order",
              "key": "difference_order",
              "type": "select",
              "label_code": "analysis.ctrl.difference_order",
              "help_code": "analysis.help.difference_order",
              "default": "first_minus_second",
              "options_from": "analysis.opt.difference_order",
              "values": [
                "first_minus_second",
                "second_minus_first"
              ],
              "option_help": {
                "first_minus_second": "analysis.opt.diff_first_second",
                "second_minus_first": "analysis.opt.diff_second_first"
              },
              "glossary_codes": [
                "stats.difference_order"
              ]
            },
            {
              "id": "analysis-ci",
              "key": "ci",
              "type": "checkbox",
              "label_code": "analysis.ctrl.ci",
              "help_code": "analysis.help.ci",
              "default": false,
              "glossary_codes": [
                "stats.confidence_interval",
                "stats.difference_order"
              ]
            },
            {
              "id": "analysis-effect-sizes",
              "key": "effect_sizes",
              "type": "checkbox",
              "label_code": "analysis.ctrl.effect_sizes",
              "help_code": "analysis.help.effect_sizes",
              "default": false,
              "glossary_codes": [
                "stats.effect_size",
                "stats.cohens_d",
                "stats.hedges_g",
                "stats.glass_delta"
              ]
            },
            {
              "id": "analysis-aicc",
              "key": "aicc",
              "type": "checkbox",
              "label_code": "analysis.ctrl.aicc",
              "help_code": "analysis.help.aicc",
              "default": false,
              "glossary_codes": [
                "stats.aicc"
              ]
            },
            {
              "type": "static",
              "text_code": "analysis.notes.t_test_approx",
              "static_kind": "message"
            },
            {
              "type": "static",
              "text_code": "analysis.notes.aicc_approx",
              "static_kind": "message"
            }
          ]
        },
        {
          "id": "residuals",
          "label_code": "analysis.tab.residuals",
          "help_code": "analysis.help.tab.residuals",
          "controls": [
            {
              "id": "analysis-residuals",
              "key": "residuals",
              "type": "checkbox",
              "label_code": "analysis.ctrl.residuals",
              "help_code": "analysis.help.residuals",
              "default": false,
              "glossary_codes": [
                "stats.residual"
              ]
            },
            {
              "id": "analysis-residual-heteroscedastic",
              "key": "residual_heteroscedastic",
              "type": "checkbox",
              "label_code": "analysis.ctrl.residual_hetero",
              "help_code": "analysis.help.residual_hetero",
              "default": true,
              "glossary_codes": [
                "stats.brown_forsythe",
                "stats.bartlett"
              ]
            },
            {
              "id": "analysis-residual-normality",
              "key": "residual_normality",
              "type": "checkbox",
              "label_code": "analysis.ctrl.residual_normality",
              "help_code": "analysis.help.residual_normality",
              "default": false,
              "glossary_codes": [
                "stats.normality",
                "stats.dagostino",
                "stats.anderson_darling",
                "stats.shapiro",
                "stats.kolmogorov_smirnov"
              ]
            },
            {
              "type": "static",
              "text_code": "analysis.notes.residual_approx",
              "static_kind": "message"
            }
          ]
        },
        {
          "id": "report",
          "label_code": "analysis.tab.report",
          "help_code": "analysis.help.tab.report",
          "controls": [
            {
              "id": "analysis-figure-type",
              "key": "figure_type",
              "type": "figure_picker",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.figure.none",
                  "help_code": "analysis.figure.none_help"
                },
                {
                  "value": "boxplot",
                  "label_code": "analysis.figure.boxplot",
                  "help_code": "analysis.figure.boxplot_help"
                },
                {
                  "value": "line_chart",
                  "label_code": "analysis.figure.line_chart",
                  "help_code": "analysis.figure.line_chart_help"
                }
              ],
              "glossary_codes": [
                "analysis.figure.boxplot",
                "analysis.figure.line_chart",
                "analysis.figure.method"
              ]
            },
            {
              "id": "analysis-figure-params",
              "key": "__figure_params__",
              "type": "figure_params",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": ""
            },
            {
              "id": "analysis-group-by",
              "key": "group_by",
              "type": "select",
              "label_code": "analysis.ctrl.group_by",
              "help_code": "analysis.help.group_by",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.opt.group_by_group",
                  "help_code": "analysis.help.group_by"
                },
                {
                  "value": "group,sample",
                  "label_code": "analysis.opt.group_by_sample",
                  "help_code": "analysis.help.group_by"
                }
              ]
            }
          ]
        }
      ],
      "glossary_codes": [
        "stats.welch",
        "stats.student_t",
        "stats.paired_t",
        "stats.lognormal_welch_t",
        "stats.lognormal_t",
        "stats.ratio_paired_t",
        "stats.mann_whitney",
        "stats.wilcoxon",
        "stats.kolmogorov_smirnov",
        "stats.design",
        "stats.alternative",
        "stats.difference_order",
        "stats.p_value",
        "stats.significance_stars",
        "stats.confidence_level",
        "stats.confidence_interval",
        "stats.effect_size",
        "stats.cohens_d",
        "stats.hedges_g",
        "stats.glass_delta",
        "stats.aicc",
        "stats.residual",
        "stats.brown_forsythe",
        "stats.dagostino",
        "stats.anderson_darling",
        "stats.shapiro",
        "stats.kolmogorov_smirnov"
      ],
      "param_keys": [
        "aicc",
        "alpha",
        "alternative",
        "ci",
        "confidence",
        "control",
        "design",
        "difference_order",
        "distribution",
        "effect_sizes",
        "equal_var",
        "figure",
        "figure_type",
        "group_by",
        "p_digits",
        "p_style",
        "residual_diagnostics",
        "residuals",
        "series",
        "test",
        "timeout"
      ]
    },
    "rank_test": {
      "tabs": [
        {
          "id": "design",
          "label_code": "analysis.tab.design",
          "help_code": "analysis.help.tab.design",
          "controls": [
            {
              "id": "analysis-test",
              "key": "test",
              "type": "select",
              "label_code": "analysis.ctrl.test",
              "help_code": "analysis.help.test",
              "default": "mannwhitney",
              "options_from": "analysis.test.rank_test",
              "values": [
                "mannwhitney",
                "kruskal"
              ],
              "option_help": {
                "mannwhitney": "stats.mann_whitney",
                "kruskal": "stats.kruskal"
              },
              "glossary_codes": [
                "stats.mann_whitney",
                "stats.kruskal"
              ]
            }
          ]
        },
        {
          "id": "options",
          "label_code": "analysis.tab.options",
          "help_code": "analysis.help.tab.options",
          "controls": [
            {
              "id": "analysis-confidence",
              "key": "confidence",
              "type": "number",
              "label_code": "analysis.ctrl.confidence",
              "help_code": "analysis.help.confidence",
              "default": 95,
              "min": 50,
              "max": 99.9,
              "step": 0.1,
              "hint_code": "analysis.l1316_0",
              "glossary_codes": [
                "stats.confidence_level",
                "stats.confidence_interval"
              ]
            },
            {
              "id": "analysis-p-style",
              "key": "p_style",
              "type": "select",
              "label_code": "analysis.ctrl.p_style",
              "help_code": "analysis.help.p_style",
              "default": "gp",
              "options": [
                {
                  "value": "gp",
                  "label_code": "analysis.pstyle.gp",
                  "help_code": "analysis.help.p_gp"
                },
                {
                  "value": "apa",
                  "label_code": "analysis.pstyle.apa",
                  "help_code": "analysis.help.p_apa"
                },
                {
                  "value": "nejm",
                  "label_code": "analysis.pstyle.nejm",
                  "help_code": "analysis.help.p_nejm"
                }
              ],
              "glossary_codes": [
                "stats.p_value",
                "stats.significance_stars"
              ]
            },
            {
              "id": "analysis-p-digits",
              "key": "p_digits",
              "type": "number",
              "label_code": "analysis.ctrl.p_digits",
              "help_code": "analysis.help.p_digits",
              "default": 4,
              "min": 1,
              "max": 15,
              "step": 1
            }
          ]
        },
        {
          "id": "report",
          "label_code": "analysis.tab.report",
          "help_code": "analysis.help.tab.report",
          "controls": [
            {
              "id": "analysis-figure-type",
              "key": "figure_type",
              "type": "figure_picker",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.figure.none",
                  "help_code": "analysis.figure.none_help"
                },
                {
                  "value": "boxplot",
                  "label_code": "analysis.figure.boxplot",
                  "help_code": "analysis.figure.boxplot_help"
                },
                {
                  "value": "line_chart",
                  "label_code": "analysis.figure.line_chart",
                  "help_code": "analysis.figure.line_chart_help"
                }
              ],
              "glossary_codes": [
                "analysis.figure.boxplot",
                "analysis.figure.line_chart",
                "analysis.figure.method"
              ]
            },
            {
              "id": "analysis-figure-params",
              "key": "__figure_params__",
              "type": "figure_params",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": ""
            },
            {
              "id": "analysis-group-by",
              "key": "group_by",
              "type": "select",
              "label_code": "analysis.ctrl.group_by",
              "help_code": "analysis.help.group_by",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.opt.group_by_group",
                  "help_code": "analysis.help.group_by"
                },
                {
                  "value": "group,sample",
                  "label_code": "analysis.opt.group_by_sample",
                  "help_code": "analysis.help.group_by"
                }
              ]
            }
          ]
        }
      ],
      "glossary_codes": [
        "stats.mann_whitney",
        "stats.kruskal",
        "stats.p_value",
        "stats.significance_stars",
        "stats.confidence_level"
      ],
      "param_keys": [
        "alpha",
        "confidence",
        "control",
        "equal_var",
        "figure",
        "figure_type",
        "group_by",
        "p_digits",
        "p_style",
        "series",
        "test",
        "timeout"
      ]
    },
    "variance_homogeneity": {
      "tabs": [
        {
          "id": "design",
          "label_code": "analysis.tab.design",
          "help_code": "analysis.help.tab.design",
          "controls": [
            {
              "id": "analysis-test",
              "key": "test",
              "type": "select",
              "label_code": "analysis.ctrl.test",
              "help_code": "analysis.help.test",
              "default": "levene",
              "options_from": "analysis.test.variance_homogeneity",
              "values": [
                "levene",
                "bartlett",
                "fligner"
              ],
              "option_help": {
                "levene": "stats.levene",
                "bartlett": "stats.bartlett",
                "fligner": "stats.fligner"
              },
              "glossary_codes": [
                "stats.variance_homogeneity",
                "stats.levene",
                "stats.bartlett",
                "stats.fligner"
              ]
            }
          ]
        },
        {
          "id": "options",
          "label_code": "analysis.tab.options",
          "help_code": "analysis.help.tab.options",
          "controls": [
            {
              "id": "analysis-confidence",
              "key": "confidence",
              "type": "number",
              "label_code": "analysis.ctrl.confidence",
              "help_code": "analysis.help.confidence",
              "default": 95,
              "min": 50,
              "max": 99.9,
              "step": 0.1,
              "hint_code": "analysis.l1316_0",
              "glossary_codes": [
                "stats.confidence_level",
                "stats.confidence_interval"
              ]
            },
            {
              "id": "analysis-p-style",
              "key": "p_style",
              "type": "select",
              "label_code": "analysis.ctrl.p_style",
              "help_code": "analysis.help.p_style",
              "default": "gp",
              "options": [
                {
                  "value": "gp",
                  "label_code": "analysis.pstyle.gp",
                  "help_code": "analysis.help.p_gp"
                },
                {
                  "value": "apa",
                  "label_code": "analysis.pstyle.apa",
                  "help_code": "analysis.help.p_apa"
                },
                {
                  "value": "nejm",
                  "label_code": "analysis.pstyle.nejm",
                  "help_code": "analysis.help.p_nejm"
                }
              ],
              "glossary_codes": [
                "stats.p_value",
                "stats.significance_stars"
              ]
            },
            {
              "id": "analysis-p-digits",
              "key": "p_digits",
              "type": "number",
              "label_code": "analysis.ctrl.p_digits",
              "help_code": "analysis.help.p_digits",
              "default": 4,
              "min": 1,
              "max": 15,
              "step": 1
            }
          ]
        },
        {
          "id": "report",
          "label_code": "analysis.tab.report",
          "help_code": "analysis.help.tab.report",
          "controls": [
            {
              "id": "analysis-figure-type",
              "key": "figure_type",
              "type": "figure_picker",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.figure.none",
                  "help_code": "analysis.figure.none_help"
                },
                {
                  "value": "boxplot",
                  "label_code": "analysis.figure.boxplot",
                  "help_code": "analysis.figure.boxplot_help"
                },
                {
                  "value": "line_chart",
                  "label_code": "analysis.figure.line_chart",
                  "help_code": "analysis.figure.line_chart_help"
                }
              ],
              "glossary_codes": [
                "analysis.figure.boxplot",
                "analysis.figure.line_chart",
                "analysis.figure.method"
              ]
            },
            {
              "id": "analysis-figure-params",
              "key": "__figure_params__",
              "type": "figure_params",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": ""
            },
            {
              "id": "analysis-group-by",
              "key": "group_by",
              "type": "select",
              "label_code": "analysis.ctrl.group_by",
              "help_code": "analysis.help.group_by",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.opt.group_by_group",
                  "help_code": "analysis.help.group_by"
                },
                {
                  "value": "group,sample",
                  "label_code": "analysis.opt.group_by_sample",
                  "help_code": "analysis.help.group_by"
                }
              ]
            }
          ]
        }
      ],
      "glossary_codes": [
        "stats.variance_homogeneity",
        "stats.levene",
        "stats.bartlett",
        "stats.fligner",
        "stats.p_value",
        "stats.significance_stars"
      ],
      "param_keys": [
        "alpha",
        "confidence",
        "control",
        "equal_var",
        "figure",
        "figure_type",
        "group_by",
        "p_digits",
        "p_style",
        "series",
        "test",
        "timeout"
      ]
    },
    "normality": {
      "tabs": [
        {
          "id": "design",
          "label_code": "analysis.tab.design",
          "help_code": "analysis.help.tab.design",
          "controls": [
            {
              "id": "analysis-test",
              "key": "test",
              "type": "select",
              "label_code": "analysis.ctrl.test",
              "help_code": "analysis.help.test",
              "default": "shapiro",
              "options_from": "analysis.test.normality",
              "values": [
                "shapiro",
                "normaltest",
                "anderson"
              ],
              "option_help": {
                "shapiro": "stats.shapiro",
                "normaltest": "stats.normaltest",
                "anderson": "stats.anderson"
              },
              "glossary_codes": [
                "stats.normality",
                "stats.shapiro",
                "stats.normaltest",
                "stats.anderson"
              ]
            }
          ]
        },
        {
          "id": "options",
          "label_code": "analysis.tab.options",
          "help_code": "analysis.help.tab.options",
          "controls": [
            {
              "id": "analysis-confidence",
              "key": "confidence",
              "type": "number",
              "label_code": "analysis.ctrl.confidence",
              "help_code": "analysis.help.confidence",
              "default": 95,
              "min": 50,
              "max": 99.9,
              "step": 0.1,
              "hint_code": "analysis.l1316_0",
              "glossary_codes": [
                "stats.confidence_level",
                "stats.confidence_interval"
              ]
            },
            {
              "id": "analysis-p-style",
              "key": "p_style",
              "type": "select",
              "label_code": "analysis.ctrl.p_style",
              "help_code": "analysis.help.p_style",
              "default": "gp",
              "options": [
                {
                  "value": "gp",
                  "label_code": "analysis.pstyle.gp",
                  "help_code": "analysis.help.p_gp"
                },
                {
                  "value": "apa",
                  "label_code": "analysis.pstyle.apa",
                  "help_code": "analysis.help.p_apa"
                },
                {
                  "value": "nejm",
                  "label_code": "analysis.pstyle.nejm",
                  "help_code": "analysis.help.p_nejm"
                }
              ],
              "glossary_codes": [
                "stats.p_value",
                "stats.significance_stars"
              ]
            },
            {
              "id": "analysis-p-digits",
              "key": "p_digits",
              "type": "number",
              "label_code": "analysis.ctrl.p_digits",
              "help_code": "analysis.help.p_digits",
              "default": 4,
              "min": 1,
              "max": 15,
              "step": 1
            }
          ]
        },
        {
          "id": "report",
          "label_code": "analysis.tab.report",
          "help_code": "analysis.help.tab.report",
          "controls": [
            {
              "id": "analysis-figure-type",
              "key": "figure_type",
              "type": "figure_picker",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.figure.none",
                  "help_code": "analysis.figure.none_help"
                },
                {
                  "value": "boxplot",
                  "label_code": "analysis.figure.boxplot",
                  "help_code": "analysis.figure.boxplot_help"
                },
                {
                  "value": "line_chart",
                  "label_code": "analysis.figure.line_chart",
                  "help_code": "analysis.figure.line_chart_help"
                }
              ],
              "glossary_codes": [
                "analysis.figure.boxplot",
                "analysis.figure.line_chart",
                "analysis.figure.method"
              ]
            },
            {
              "id": "analysis-figure-params",
              "key": "__figure_params__",
              "type": "figure_params",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": ""
            },
            {
              "id": "analysis-group-by",
              "key": "group_by",
              "type": "select",
              "label_code": "analysis.ctrl.group_by",
              "help_code": "analysis.help.group_by",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.opt.group_by_group",
                  "help_code": "analysis.help.group_by"
                },
                {
                  "value": "group,sample",
                  "label_code": "analysis.opt.group_by_sample",
                  "help_code": "analysis.help.group_by"
                }
              ]
            }
          ]
        }
      ],
      "glossary_codes": [
        "stats.normality",
        "stats.shapiro",
        "stats.normaltest",
        "stats.anderson",
        "stats.p_value",
        "stats.significance_stars"
      ],
      "param_keys": [
        "alpha",
        "confidence",
        "control",
        "equal_var",
        "figure",
        "figure_type",
        "group_by",
        "p_digits",
        "p_style",
        "series",
        "test",
        "timeout"
      ]
    },
    "multiple_comparison": {
      "tabs": [
        {
          "id": "design",
          "label_code": "analysis.tab.design",
          "help_code": "analysis.help.tab.design",
          "controls": [
            {
              "id": "analysis-mc-question",
              "key": "mc_question",
              "type": "select",
              "label_code": "analysis.ctrl.mc_question",
              "help_code": "analysis.help.mc_question",
              "default": "all",
              "options_from": "analysis.mc.question",
              "values": [
                "none",
                "all",
                "control",
                "trend"
              ],
              "option_help": {
                "none": "analysis.opt.mc_none",
                "all": "analysis.opt.mc_all",
                "control": "analysis.opt.mc_control",
                "trend": "analysis.opt.mc_trend"
              },
              "glossary_codes": [
                "stats.multiple_comparison"
              ]
            },
            {
              "id": "analysis-test",
              "key": "test",
              "type": "select",
              "label_code": "analysis.ctrl.mc_test",
              "help_code": "analysis.help.mc_test",
              "default": "tukey",
              "options_from": "analysis.test.multiple_comparison",
              "values": [
                "tukey",
                "dunn",
                "games_howell",
                "dunnett"
              ],
              "option_help": {
                "tukey": "stats.tukey",
                "dunn": "stats.dunn",
                "games_howell": "stats.games_howell",
                "dunnett": "stats.dunnett"
              },
              "visible_when": {
                "any": [
                  {
                    "key": "mc_question",
                    "eq": "all"
                  },
                  {
                    "key": "mc_question",
                    "eq": "control"
                  }
                ]
              },
              "options_when": [
                {
                  "when": {
                    "key": "mc_question",
                    "eq": "all"
                  },
                  "values": [
                    "tukey",
                    "dunn",
                    "games_howell"
                  ],
                  "default": "tukey"
                },
                {
                  "when": {
                    "key": "mc_question",
                    "eq": "control"
                  },
                  "values": [
                    "dunnett"
                  ],
                  "default": "dunnett"
                },
                {
                  "when": {
                    "key": "mc_question",
                    "in": [
                      "none",
                      "trend"
                    ]
                  },
                  "values": [],
                  "default": ""
                }
              ],
              "disabled_reason_code": "analysis.mc.disabled",
              "glossary_codes": [
                "stats.tukey",
                "stats.dunn",
                "stats.games_howell",
                "stats.dunnett"
              ]
            },
            {
              "id": "analysis-control",
              "key": "mc_control",
              "type": "text",
              "label_code": "analysis.ctrl.mc_control",
              "help_code": "analysis.help.mc_control",
              "default": "",
              "row_id": "analysis-control-row",
              "placeholder_code": "analysis.placeholder.control",
              "visible_when": {
                "key": "mc_question",
                "eq": "control"
              }
            },
            {
              "type": "static",
              "text_code": "analysis.mc.unsupported",
              "static_kind": "message",
              "visible_when": {
                "key": "mc_question",
                "in": [
                  "none",
                  "trend"
                ]
              }
            }
          ]
        },
        {
          "id": "options",
          "label_code": "analysis.tab.options",
          "help_code": "analysis.help.tab.options",
          "controls": [
            {
              "id": "analysis-confidence",
              "key": "confidence",
              "type": "number",
              "label_code": "analysis.ctrl.confidence",
              "help_code": "analysis.help.confidence",
              "default": 95,
              "min": 50,
              "max": 99.9,
              "step": 0.1,
              "hint_code": "analysis.l1316_0",
              "glossary_codes": [
                "stats.confidence_level",
                "stats.confidence_interval"
              ]
            },
            {
              "id": "analysis-p-style",
              "key": "p_style",
              "type": "select",
              "label_code": "analysis.ctrl.p_style",
              "help_code": "analysis.help.p_style",
              "default": "gp",
              "options": [
                {
                  "value": "gp",
                  "label_code": "analysis.pstyle.gp",
                  "help_code": "analysis.help.p_gp"
                },
                {
                  "value": "apa",
                  "label_code": "analysis.pstyle.apa",
                  "help_code": "analysis.help.p_apa"
                },
                {
                  "value": "nejm",
                  "label_code": "analysis.pstyle.nejm",
                  "help_code": "analysis.help.p_nejm"
                }
              ],
              "glossary_codes": [
                "stats.p_value",
                "stats.significance_stars"
              ]
            },
            {
              "id": "analysis-p-digits",
              "key": "p_digits",
              "type": "number",
              "label_code": "analysis.ctrl.p_digits",
              "help_code": "analysis.help.p_digits",
              "default": 4,
              "min": 1,
              "max": 15,
              "step": 1
            }
          ]
        },
        {
          "id": "report",
          "label_code": "analysis.tab.report",
          "help_code": "analysis.help.tab.report",
          "controls": [
            {
              "id": "analysis-figure-type",
              "key": "figure_type",
              "type": "figure_picker",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.figure.none",
                  "help_code": "analysis.figure.none_help"
                },
                {
                  "value": "boxplot",
                  "label_code": "analysis.figure.boxplot",
                  "help_code": "analysis.figure.boxplot_help"
                },
                {
                  "value": "line_chart",
                  "label_code": "analysis.figure.line_chart",
                  "help_code": "analysis.figure.line_chart_help"
                }
              ],
              "glossary_codes": [
                "analysis.figure.boxplot",
                "analysis.figure.line_chart",
                "analysis.figure.method"
              ]
            },
            {
              "id": "analysis-figure-params",
              "key": "__figure_params__",
              "type": "figure_params",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": ""
            },
            {
              "id": "analysis-group-by",
              "key": "group_by",
              "type": "select",
              "label_code": "analysis.ctrl.group_by",
              "help_code": "analysis.help.group_by",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.opt.group_by_group",
                  "help_code": "analysis.help.group_by"
                },
                {
                  "value": "group,sample",
                  "label_code": "analysis.opt.group_by_sample",
                  "help_code": "analysis.help.group_by"
                }
              ]
            }
          ]
        }
      ],
      "glossary_codes": [
        "stats.multiple_comparison",
        "stats.tukey",
        "stats.dunn",
        "stats.games_howell",
        "stats.dunnett",
        "stats.p_value",
        "stats.significance_stars"
      ],
      "param_keys": [
        "alpha",
        "confidence",
        "control",
        "distribution",
        "equal_var",
        "figure",
        "figure_type",
        "group_by",
        "mc_adjusted_p",
        "mc_alpha",
        "mc_approach",
        "mc_control",
        "mc_fdr_method",
        "mc_fdr_q",
        "mc_pairs",
        "mc_question",
        "mc_swap_direction",
        "p_digits",
        "p_style",
        "series",
        "test",
        "timeout"
      ]
    },
    "anova": {
      "tabs": [
        {
          "id": "design",
          "label_code": "analysis.tab.experimental_design",
          "help_code": "analysis.help.tab.experimental_design",
          "controls": [
            {
              "id": "analysis-design",
              "key": "design",
              "type": "select",
              "label_code": "analysis.ctrl.design",
              "help_code": "analysis.help.design",
              "default": "unpaired",
              "options_from": "analysis.opt.design",
              "values": [
                "unpaired",
                "paired"
              ],
              "option_help": {
                "unpaired": "analysis.opt.design_unpair",
                "paired": "analysis.opt.design_pair"
              },
              "glossary_codes": [
                "stats.design"
              ]
            },
            {
              "id": "analysis-equal-var",
              "key": "equal_var",
              "type": "checkbox",
              "label_code": "analysis.ctrl.equal_var",
              "help_code": "analysis.help.equal_var",
              "default": true,
              "glossary_codes": [
                "stats.anova",
                "stats.variance_homogeneity"
              ]
            },
            {
              "id": "analysis-distribution",
              "key": "distribution",
              "type": "select",
              "label_code": "analysis.ctrl.distribution",
              "help_code": "analysis.help.distribution",
              "default": "normal",
              "options_from": "analysis.opt.distribution",
              "values": [
                "normal",
                "lognormal",
                "nonparametric"
              ],
              "option_help": {
                "normal": "analysis.opt.dist_normal",
                "lognormal": "analysis.opt.dist_lognormal",
                "nonparametric": "analysis.opt.dist_nonparametric"
              },
              "glossary_codes": [
                "stats.distribution",
                "stats.kruskal"
              ]
            }
          ]
        },
        {
          "id": "rm",
          "label_code": "analysis.tab.rm",
          "help_code": "analysis.help.tab.rm",
          "controls": [
            {
              "id": "analysis-rm-method",
              "key": "rm_method",
              "type": "select",
              "label_code": "analysis.ctrl.rm_method",
              "help_code": "analysis.help.rm_method",
              "default": "it_depends",
              "options_from": "analysis.opt.rm_method",
              "values": [
                "it_depends",
                "glm",
                "mixed"
              ],
              "option_help": {
                "it_depends": "analysis.opt.rm_it_depends",
                "glm": "analysis.opt.rm_glm",
                "mixed": "analysis.opt.rm_mixed"
              },
              "enabled_when": {
                "key": "design",
                "eq": "paired"
              },
              "disabled_reason_code": "analysis.rm.disabled_reason",
              "glossary_codes": [
                "stats.repeated_measures",
                "stats.mixed_model"
              ]
            },
            {
              "id": "analysis-rm-variance",
              "key": "rm_variance",
              "type": "select",
              "label_code": "analysis.ctrl.rm_variance",
              "help_code": "analysis.help.rm_variance",
              "default": "restrict",
              "options_from": "analysis.opt.rm_variance",
              "values": [
                "restrict",
                "remove_term",
                "remove_interaction_only",
                "negative_variance"
              ],
              "option_help": {
                "restrict": "analysis.opt.rm_var_restrict",
                "remove_term": "analysis.opt.rm_var_remove",
                "remove_interaction_only": "analysis.opt.rm_var_remove_interaction",
                "negative_variance": "analysis.opt.rm_var_negative"
              },
              "enabled_when": {
                "key": "design",
                "eq": "paired"
              },
              "disabled_reason_code": "analysis.rm.disabled_reason",
              "glossary_codes": [
                "stats.repeated_measures"
              ]
            },
            {
              "id": "analysis-rm-initial",
              "key": "rm_initial",
              "type": "checkbox",
              "label_code": "analysis.ctrl.rm_initial",
              "help_code": "analysis.help.rm_initial",
              "default": false,
              "enabled_when": {
                "key": "design",
                "eq": "paired"
              },
              "disabled_reason_code": "analysis.rm.disabled_reason",
              "glossary_codes": [
                "stats.mixed_model"
              ]
            },
            {
              "id": "analysis-rm-df",
              "key": "rm_df",
              "type": "select",
              "label_code": "analysis.ctrl.rm_df",
              "help_code": "analysis.help.rm_df",
              "default": "satterthwaite",
              "options_from": "analysis.opt.rm_df",
              "values": [
                "satterthwaite",
                "kenward_roger",
                "asymptotic",
                "legacy"
              ],
              "option_help": {
                "satterthwaite": "analysis.opt.rm_df_satterthwaite",
                "kenward_roger": "analysis.opt.rm_df_kenward_roger",
                "asymptotic": "analysis.opt.rm_df_asymptotic",
                "legacy": "analysis.opt.rm_df_legacy"
              },
              "enabled_when": {
                "key": "design",
                "eq": "paired"
              },
              "disabled_reason_code": "analysis.rm.disabled_reason",
              "glossary_codes": [
                "stats.mixed_model"
              ]
            },
            {
              "id": "analysis-assume-sphericity",
              "key": "assume_sphericity",
              "type": "checkbox",
              "label_code": "analysis.ctrl.assume_sphericity",
              "help_code": "analysis.help.assume_sphericity",
              "default": true,
              "enabled_when": {
                "key": "design",
                "eq": "paired"
              },
              "disabled_reason_code": "analysis.rm.disabled_reason",
              "glossary_codes": [
                "stats.sphericity"
              ]
            },
            {
              "id": "analysis-sphericity-correction",
              "key": "sphericity_correction",
              "type": "select",
              "label_code": "analysis.ctrl.sphericity_correction",
              "help_code": "analysis.help.sphericity_correction",
              "default": "gg",
              "options_from": "analysis.opt.sphericity_correction",
              "values": [
                "gg",
                "hf"
              ],
              "option_help": {
                "gg": "analysis.opt.sphericity_gg",
                "hf": "analysis.opt.sphericity_hf"
              },
              "enabled_when": {
                "key": "design",
                "eq": "paired"
              },
              "disabled_reason_code": "analysis.rm.disabled_reason",
              "visible_when": {
                "all": [
                  {
                    "key": "design",
                    "eq": "paired"
                  },
                  {
                    "key": "assume_sphericity",
                    "eq": false
                  }
                ]
              },
              "glossary_codes": [
                "stats.gg_correction",
                "stats.hf_correction"
              ]
            },
            {
              "id": "analysis-rm-post-hoc",
              "key": "rm_post_hoc",
              "type": "checkbox",
              "label_code": "analysis.ctrl.rm_post_hoc",
              "help_code": "analysis.help.rm_post_hoc",
              "default": false,
              "enabled_when": {
                "key": "design",
                "eq": "paired"
              },
              "disabled_reason_code": "analysis.rm.disabled_reason",
              "glossary_codes": [
                "stats.repeated_measures"
              ]
            },
            {
              "id": "analysis-rm-post-hoc-adjust",
              "key": "rm_post_hoc_adjust",
              "type": "select",
              "label_code": "analysis.ctrl.rm_post_hoc_adjust",
              "help_code": "analysis.help.rm_post_hoc_adjust",
              "default": "tukey",
              "options_from": "analysis.opt.rm_post_hoc_adjust",
              "values": [
                "tukey",
                "holm",
                "bonferroni",
                "sidak",
                "none"
              ],
              "option_help": {
                "tukey": "analysis.opt.rm_adj_tukey",
                "holm": "analysis.opt.rm_adj_holm",
                "bonferroni": "analysis.opt.rm_adj_bonferroni",
                "sidak": "analysis.opt.rm_adj_sidak",
                "none": "analysis.opt.rm_adj_none"
              },
              "enabled_when": {
                "key": "design",
                "eq": "paired"
              },
              "disabled_reason_code": "analysis.rm.disabled_reason",
              "visible_when": {
                "all": [
                  {
                    "key": "design",
                    "eq": "paired"
                  },
                  {
                    "key": "rm_post_hoc",
                    "eq": true
                  }
                ]
              },
              "glossary_codes": [
                "stats.repeated_measures"
              ]
            },
            {
              "type": "static",
              "text_code": "analysis.notes.rm_approx",
              "static_kind": "message"
            },
            {
              "type": "static",
              "text_code": "analysis.notes.rm_r_required",
              "static_kind": "message"
            }
          ]
        },
        {
          "id": "mc",
          "label_code": "analysis.tab.multiple_comparison",
          "help_code": "analysis.help.tab.multiple_comparison",
          "controls": [
            {
              "id": "analysis-mc-question",
              "key": "mc_question",
              "type": "select",
              "label_code": "analysis.ctrl.mc_question",
              "help_code": "analysis.help.mc_question",
              "default": "none",
              "options_from": "analysis.mc.question",
              "values": [
                "none",
                "all",
                "control",
                "pairs",
                "trend"
              ],
              "option_help": {
                "none": "analysis.opt.mc_none",
                "all": "analysis.opt.mc_all",
                "control": "analysis.opt.mc_control",
                "pairs": "analysis.opt.mc_pairs",
                "trend": "analysis.opt.mc_trend"
              },
              "glossary_codes": [
                "stats.multiple_comparison"
              ]
            },
            {
              "id": "analysis-test",
              "key": "mc_test",
              "type": "select",
              "label_code": "analysis.ctrl.mc_test",
              "help_code": "analysis.help.mc_test",
              "default": "tukey",
              "options_from": "analysis.test.multiple_comparison",
              "values": [
                "tukey",
                "dunn",
                "games_howell",
                "dunnett",
                "bonferroni",
                "sidak",
                "holm_sidak",
                "newman_keuls",
                "dunnett_t3",
                "tamhane_t2"
              ],
              "option_help": {
                "tukey": "stats.tukey",
                "dunn": "stats.dunn",
                "games_howell": "stats.games_howell",
                "dunnett": "stats.dunnett",
                "bonferroni": "stats.bonferroni",
                "sidak": "stats.sidak",
                "holm_sidak": "stats.holm_sidak",
                "newman_keuls": "stats.newman_keuls",
                "dunnett_t3": "stats.dunnett_t3",
                "tamhane_t2": "stats.tamhane_t2"
              },
              "visible_when": {
                "all": [
                  {
                    "key": "mc_question",
                    "in": [
                      "all",
                      "control",
                      "pairs"
                    ]
                  },
                  {
                    "key": "mc_approach",
                    "eq": "hypothesis"
                  }
                ]
              },
              "options_when": [
                {
                  "when": {
                    "all": [
                      {
                        "key": "mc_question",
                        "eq": "all"
                      },
                      {
                        "key": "equal_var",
                        "eq": true
                      }
                    ]
                  },
                  "values": [
                    "tukey",
                    "bonferroni",
                    "sidak",
                    "holm_sidak",
                    "newman_keuls",
                    "dunn"
                  ],
                  "default": "tukey"
                },
                {
                  "when": {
                    "all": [
                      {
                        "key": "mc_question",
                        "eq": "all"
                      },
                      {
                        "key": "equal_var",
                        "eq": false
                      }
                    ]
                  },
                  "values": [
                    "games_howell",
                    "dunnett_t3",
                    "tamhane_t2",
                    "dunn"
                  ],
                  "default": "games_howell"
                },
                {
                  "when": {
                    "all": [
                      {
                        "key": "mc_question",
                        "eq": "control"
                      },
                      {
                        "key": "equal_var",
                        "eq": true
                      }
                    ]
                  },
                  "values": [
                    "dunnett",
                    "bonferroni",
                    "sidak",
                    "holm_sidak"
                  ],
                  "default": "dunnett"
                },
                {
                  "when": {
                    "all": [
                      {
                        "key": "mc_question",
                        "eq": "control"
                      },
                      {
                        "key": "equal_var",
                        "eq": false
                      }
                    ]
                  },
                  "values": [
                    "dunnett_t3",
                    "tamhane_t2"
                  ],
                  "default": "dunnett_t3"
                },
                {
                  "when": {
                    "all": [
                      {
                        "key": "mc_question",
                        "eq": "pairs"
                      },
                      {
                        "key": "equal_var",
                        "eq": true
                      }
                    ]
                  },
                  "values": [
                    "bonferroni",
                    "sidak",
                    "holm_sidak"
                  ],
                  "default": "bonferroni"
                },
                {
                  "when": {
                    "all": [
                      {
                        "key": "mc_question",
                        "eq": "pairs"
                      },
                      {
                        "key": "equal_var",
                        "eq": false
                      }
                    ]
                  },
                  "values": [
                    "games_howell",
                    "dunnett_t3",
                    "tamhane_t2"
                  ],
                  "default": "games_howell"
                },
                {
                  "when": {
                    "all": [
                      {
                        "key": "mc_question",
                        "eq": "trend"
                      }
                    ]
                  },
                  "values": [],
                  "default": ""
                }
              ],
              "disabled_reason_code": "analysis.mc.anova_unsupported",
              "glossary_codes": [
                "stats.tukey",
                "stats.dunn",
                "stats.games_howell",
                "stats.dunnett",
                "stats.bonferroni",
                "stats.sidak",
                "stats.holm_sidak",
                "stats.newman_keuls",
                "stats.dunnett_t3",
                "stats.tamhane_t2"
              ]
            },
            {
              "id": "analysis-control",
              "key": "mc_control",
              "type": "text",
              "label_code": "analysis.ctrl.mc_control",
              "help_code": "analysis.help.mc_control",
              "default": "",
              "row_id": "analysis-control-row",
              "placeholder_code": "analysis.placeholder.control",
              "visible_when": {
                "key": "mc_question",
                "eq": "control"
              },
              "glossary_codes": [
                "stats.multiple_comparison"
              ]
            },
            {
              "id": "analysis-mc-pairs",
              "key": "mc_pairs",
              "type": "text",
              "label_code": "analysis.ctrl.mc_pairs",
              "help_code": "analysis.help.mc_pairs",
              "default": "",
              "row_id": "analysis-mc-pairs-row",
              "placeholder_code": "analysis.placeholder.mc_pairs",
              "visible_when": {
                "key": "mc_question",
                "eq": "pairs"
              },
              "glossary_codes": [
                "stats.multiple_comparison"
              ]
            },
            {
              "type": "static",
              "text_code": "analysis.mc.auto_route",
              "static_kind": "message",
              "visible_when": {
                "key": "mc_approach",
                "in": [
                  "fdr",
                  "none"
                ]
              }
            },
            {
              "type": "static",
              "text_code": "analysis.mc.trend_note",
              "static_kind": "message",
              "visible_when": {
                "key": "mc_question",
                "eq": "trend"
              }
            }
          ]
        },
        {
          "id": "options",
          "label_code": "analysis.tab.options",
          "help_code": "analysis.help.tab.options",
          "controls": [
            {
              "id": "analysis-confidence",
              "key": "confidence",
              "type": "number",
              "label_code": "analysis.ctrl.confidence",
              "help_code": "analysis.help.confidence",
              "default": 95,
              "min": 50,
              "max": 99.9,
              "step": 0.1,
              "hint_code": "analysis.l1316_0",
              "glossary_codes": [
                "stats.confidence_level",
                "stats.confidence_interval"
              ]
            },
            {
              "id": "analysis-p-style",
              "key": "p_style",
              "type": "select",
              "label_code": "analysis.ctrl.p_style",
              "help_code": "analysis.help.p_style",
              "default": "gp",
              "options": [
                {
                  "value": "gp",
                  "label_code": "analysis.pstyle.gp",
                  "help_code": "analysis.help.p_gp"
                },
                {
                  "value": "apa",
                  "label_code": "analysis.pstyle.apa",
                  "help_code": "analysis.help.p_apa"
                },
                {
                  "value": "nejm",
                  "label_code": "analysis.pstyle.nejm",
                  "help_code": "analysis.help.p_nejm"
                }
              ],
              "glossary_codes": [
                "stats.p_value",
                "stats.significance_stars"
              ]
            },
            {
              "id": "analysis-p-digits",
              "key": "p_digits",
              "type": "number",
              "label_code": "analysis.ctrl.p_digits",
              "help_code": "analysis.help.p_digits",
              "default": 4,
              "min": 1,
              "max": 15,
              "step": 1
            },
            {
              "id": "analysis-mc-approach",
              "key": "mc_approach",
              "type": "select",
              "label_code": "analysis.ctrl.mc_approach",
              "help_code": "analysis.help.mc_approach",
              "default": "hypothesis",
              "options_from": "analysis.opt.mc_approach",
              "values": [
                "hypothesis",
                "fdr",
                "none"
              ],
              "option_help": {
                "hypothesis": "analysis.opt.approach_hypothesis",
                "fdr": "analysis.opt.approach_fdr",
                "none": "analysis.opt.approach_none"
              },
              "glossary_codes": [
                "stats.multiple_comparison",
                "stats.fdr"
              ]
            },
            {
              "id": "analysis-mc-fdr-method",
              "key": "mc_fdr_method",
              "type": "select",
              "label_code": "analysis.ctrl.mc_fdr_method",
              "help_code": "analysis.help.mc_fdr_method",
              "default": "bh",
              "options_from": "analysis.opt.fdr_method",
              "values": [
                "bh",
                "by",
                "tsbky"
              ],
              "option_help": {
                "bh": "analysis.opt.fdr_bh",
                "by": "analysis.opt.fdr_by",
                "tsbky": "analysis.opt.fdr_tsbky"
              },
              "visible_when": {
                "key": "mc_approach",
                "eq": "fdr"
              },
              "glossary_codes": [
                "stats.fdr"
              ]
            },
            {
              "id": "analysis-mc-fdr-q",
              "key": "mc_fdr_q",
              "type": "number",
              "label_code": "analysis.ctrl.mc_fdr_q",
              "help_code": "analysis.help.mc_fdr_q",
              "default": 5,
              "min": 0.1,
              "max": 50,
              "step": 0.1,
              "visible_when": {
                "key": "mc_approach",
                "eq": "fdr"
              },
              "glossary_codes": [
                "stats.fdr"
              ]
            },
            {
              "id": "analysis-mc-adjusted-p",
              "key": "mc_adjusted_p",
              "type": "checkbox",
              "label_code": "analysis.ctrl.mc_adjusted_p",
              "help_code": "analysis.help.mc_adjusted_p",
              "default": true,
              "visible_when": {
                "key": "mc_approach",
                "eq": "hypothesis"
              },
              "glossary_codes": [
                "stats.multiple_comparison",
                "stats.adjusted_p"
              ]
            },
            {
              "id": "analysis-mc-swap",
              "key": "mc_swap_direction",
              "type": "checkbox",
              "label_code": "analysis.ctrl.mc_swap",
              "help_code": "analysis.help.mc_swap",
              "default": false,
              "glossary_codes": [
                "stats.multiple_comparison"
              ]
            },
            {
              "id": "analysis-mc-alpha",
              "key": "mc_alpha",
              "type": "number",
              "label_code": "analysis.ctrl.mc_alpha",
              "help_code": "analysis.help.mc_alpha",
              "default": 0.05,
              "min": 0.001,
              "max": 0.5,
              "step": 0.01,
              "glossary_codes": [
                "stats.confidence_level"
              ]
            },
            {
              "id": "analysis-effect-sizes",
              "key": "effect_sizes",
              "type": "checkbox",
              "label_code": "analysis.ctrl.effect_sizes",
              "help_code": "analysis.help.effect_sizes",
              "default": false,
              "glossary_codes": [
                "stats.effect_size"
              ]
            },
            {
              "id": "analysis-aicc",
              "key": "aicc",
              "type": "checkbox",
              "label_code": "analysis.ctrl.aicc",
              "help_code": "analysis.help.aicc",
              "default": false,
              "glossary_codes": [
                "stats.aicc"
              ]
            },
            {
              "type": "static",
              "text_code": "analysis.notes.aicc_approx",
              "static_kind": "message"
            },
            {
              "type": "static",
              "text_code": "analysis.notes.descriptive_always",
              "static_kind": "message"
            }
          ]
        },
        {
          "id": "residuals",
          "label_code": "analysis.tab.residuals",
          "help_code": "analysis.help.tab.residuals",
          "controls": [
            {
              "id": "analysis-residuals",
              "key": "residuals",
              "type": "checkbox",
              "label_code": "analysis.ctrl.residuals",
              "help_code": "analysis.help.residuals",
              "default": false,
              "glossary_codes": [
                "stats.residual"
              ]
            },
            {
              "id": "analysis-residual-heteroscedastic",
              "key": "residual_heteroscedastic",
              "type": "checkbox",
              "label_code": "analysis.ctrl.residual_hetero",
              "help_code": "analysis.help.residual_hetero",
              "default": true,
              "glossary_codes": [
                "stats.brown_forsythe",
                "stats.bartlett"
              ]
            },
            {
              "id": "analysis-residual-normality",
              "key": "residual_normality",
              "type": "checkbox",
              "label_code": "analysis.ctrl.residual_normality",
              "help_code": "analysis.help.residual_normality",
              "default": false,
              "glossary_codes": [
                "stats.normality",
                "stats.dagostino",
                "stats.anderson_darling",
                "stats.shapiro",
                "stats.kolmogorov_smirnov"
              ]
            },
            {
              "type": "static",
              "text_code": "analysis.notes.residual_approx",
              "static_kind": "message"
            }
          ]
        },
        {
          "id": "report",
          "label_code": "analysis.tab.report",
          "help_code": "analysis.help.tab.report",
          "controls": [
            {
              "id": "analysis-figure-type",
              "key": "figure_type",
              "type": "figure_picker",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.figure.none",
                  "help_code": "analysis.figure.none_help"
                },
                {
                  "value": "boxplot",
                  "label_code": "analysis.figure.boxplot",
                  "help_code": "analysis.figure.boxplot_help"
                },
                {
                  "value": "line_chart",
                  "label_code": "analysis.figure.line_chart",
                  "help_code": "analysis.figure.line_chart_help"
                }
              ],
              "glossary_codes": [
                "analysis.figure.boxplot",
                "analysis.figure.line_chart",
                "analysis.figure.method"
              ]
            },
            {
              "id": "analysis-figure-params",
              "key": "__figure_params__",
              "type": "figure_params",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": ""
            },
            {
              "id": "analysis-group-by",
              "key": "group_by",
              "type": "select",
              "label_code": "analysis.ctrl.group_by",
              "help_code": "analysis.help.group_by",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.opt.group_by_group",
                  "help_code": "analysis.help.group_by"
                },
                {
                  "value": "group,sample",
                  "label_code": "analysis.opt.group_by_sample",
                  "help_code": "analysis.help.group_by"
                }
              ]
            }
          ]
        }
      ],
      "glossary_codes": [
        "stats.anova",
        "stats.variance_homogeneity",
        "stats.multiple_comparison",
        "stats.tukey",
        "stats.dunn",
        "stats.games_howell",
        "stats.dunnett",
        "stats.p_value",
        "stats.significance_stars",
        "stats.confidence_level",
        "stats.confidence_interval",
        "stats.distribution",
        "stats.fdr",
        "stats.adjusted_p",
        "stats.effect_size",
        "stats.aicc",
        "stats.residual",
        "stats.brown_forsythe",
        "stats.dagostino",
        "stats.anderson_darling",
        "stats.shapiro",
        "stats.kolmogorov_smirnov",
        "stats.design",
        "stats.repeated_measures",
        "stats.mixed_model",
        "stats.sphericity",
        "stats.mauchly",
        "stats.gg_correction",
        "stats.hf_correction"
      ],
      "param_keys": [
        "aicc",
        "alpha",
        "assume_sphericity",
        "confidence",
        "control",
        "design",
        "distribution",
        "effect_sizes",
        "equal_var",
        "figure",
        "figure_type",
        "group_by",
        "mc_adjusted_p",
        "mc_alpha",
        "mc_approach",
        "mc_control",
        "mc_fdr_method",
        "mc_fdr_q",
        "mc_pairs",
        "mc_question",
        "mc_swap_direction",
        "mc_test",
        "p_digits",
        "p_style",
        "residual_diagnostics",
        "residual_heteroscedastic",
        "residual_normality",
        "residuals",
        "rm_df",
        "rm_initial",
        "rm_method",
        "rm_post_hoc",
        "rm_post_hoc_adjust",
        "rm_variance",
        "series",
        "sphericity_correction",
        "test",
        "timeout"
      ]
    },
    "linear_regression": {
      "tabs": [
        {
          "id": "design",
          "label_code": "analysis.tab.design",
          "help_code": "analysis.help.tab.design",
          "controls": [
            {
              "id": "analysis-invert-y",
              "key": "invert_y",
              "type": "text",
              "label_code": "analysis.ctrl.invert_y",
              "help_code": "analysis.help.invert_y",
              "default": "",
              "placeholder_code": "analysis.placeholder.invert_y"
            },
            {
              "type": "static",
              "text_code": "analysis.help.linear_hint",
              "static_kind": "message"
            }
          ]
        },
        {
          "id": "options",
          "label_code": "analysis.tab.options",
          "help_code": "analysis.help.tab.options",
          "controls": [
            {
              "id": "analysis-confidence",
              "key": "confidence",
              "type": "number",
              "label_code": "analysis.ctrl.confidence",
              "help_code": "analysis.help.confidence",
              "default": 95,
              "min": 50,
              "max": 99.9,
              "step": 0.1,
              "hint_code": "analysis.l1316_0",
              "glossary_codes": [
                "stats.confidence_level",
                "stats.confidence_interval"
              ]
            },
            {
              "id": "analysis-p-style",
              "key": "p_style",
              "type": "select",
              "label_code": "analysis.ctrl.p_style",
              "help_code": "analysis.help.p_style",
              "default": "gp",
              "options": [
                {
                  "value": "gp",
                  "label_code": "analysis.pstyle.gp",
                  "help_code": "analysis.help.p_gp"
                },
                {
                  "value": "apa",
                  "label_code": "analysis.pstyle.apa",
                  "help_code": "analysis.help.p_apa"
                },
                {
                  "value": "nejm",
                  "label_code": "analysis.pstyle.nejm",
                  "help_code": "analysis.help.p_nejm"
                }
              ],
              "glossary_codes": [
                "stats.p_value",
                "stats.significance_stars"
              ]
            },
            {
              "id": "analysis-p-digits",
              "key": "p_digits",
              "type": "number",
              "label_code": "analysis.ctrl.p_digits",
              "help_code": "analysis.help.p_digits",
              "default": 4,
              "min": 1,
              "max": 15,
              "step": 1
            }
          ]
        },
        {
          "id": "report",
          "label_code": "analysis.tab.report",
          "help_code": "analysis.help.tab.report",
          "controls": [
            {
              "id": "analysis-figure-type",
              "key": "figure_type",
              "type": "figure_picker",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.figure.none",
                  "help_code": "analysis.figure.none_help"
                },
                {
                  "value": "boxplot",
                  "label_code": "analysis.figure.boxplot",
                  "help_code": "analysis.figure.boxplot_help"
                },
                {
                  "value": "line_chart",
                  "label_code": "analysis.figure.line_chart",
                  "help_code": "analysis.figure.line_chart_help"
                }
              ],
              "glossary_codes": [
                "analysis.figure.boxplot",
                "analysis.figure.line_chart",
                "analysis.figure.method"
              ]
            },
            {
              "id": "analysis-figure-params",
              "key": "__figure_params__",
              "type": "figure_params",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": ""
            },
            {
              "id": "analysis-group-by",
              "key": "group_by",
              "type": "select",
              "label_code": "analysis.ctrl.group_by",
              "help_code": "analysis.help.group_by",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.opt.group_by_group",
                  "help_code": "analysis.help.group_by"
                },
                {
                  "value": "group,sample",
                  "label_code": "analysis.opt.group_by_sample",
                  "help_code": "analysis.help.group_by"
                }
              ]
            }
          ]
        }
      ],
      "glossary_codes": [
        "stats.p_value",
        "stats.significance_stars",
        "stats.confidence_level",
        "stats.confidence_interval"
      ],
      "param_keys": [
        "alpha",
        "confidence",
        "control",
        "equal_var",
        "figure",
        "figure_type",
        "group_by",
        "invert_y",
        "p_digits",
        "p_style",
        "series",
        "test",
        "timeout"
      ]
    },
    "dose_response": {
      "tabs": [
        {
          "id": "design",
          "label_code": "analysis.tab.design",
          "help_code": "analysis.help.tab.design",
          "controls": [
            {
              "id": "analysis-model",
              "key": "model",
              "type": "select",
              "label_code": "analysis.ctrl.model",
              "help_code": "analysis.help.model",
              "default": "LL.4",
              "options": [
                {
                  "value": "LL.4",
                  "label_code": "analysis.opt.model_ll4",
                  "help_code": "analysis.help.model"
                },
                {
                  "value": "LL.3",
                  "label_code": "analysis.opt.model_ll3",
                  "help_code": "analysis.help.model"
                },
                {
                  "value": "W1.4",
                  "label_code": "analysis.opt.model_w14",
                  "help_code": "analysis.help.model"
                },
                {
                  "value": "BC.5",
                  "label_code": "analysis.opt.model_bc5",
                  "help_code": "analysis.help.model"
                }
              ],
              "glossary_codes": [
                "stats.dose_response",
                "stats.ec50"
              ]
            },
            {
              "id": "analysis-reference",
              "key": "reference",
              "type": "text",
              "label_code": "analysis.ctrl.reference",
              "help_code": "analysis.help.reference",
              "default": "",
              "placeholder_code": "analysis.placeholder.reference"
            }
          ]
        },
        {
          "id": "options",
          "label_code": "analysis.tab.options",
          "help_code": "analysis.help.tab.options",
          "controls": [
            {
              "id": "analysis-confidence",
              "key": "confidence",
              "type": "number",
              "label_code": "analysis.ctrl.confidence",
              "help_code": "analysis.help.confidence",
              "default": 95,
              "min": 50,
              "max": 99.9,
              "step": 0.1,
              "hint_code": "analysis.l1316_0",
              "glossary_codes": [
                "stats.confidence_level",
                "stats.confidence_interval"
              ]
            },
            {
              "id": "analysis-p-style",
              "key": "p_style",
              "type": "select",
              "label_code": "analysis.ctrl.p_style",
              "help_code": "analysis.help.p_style",
              "default": "gp",
              "options": [
                {
                  "value": "gp",
                  "label_code": "analysis.pstyle.gp",
                  "help_code": "analysis.help.p_gp"
                },
                {
                  "value": "apa",
                  "label_code": "analysis.pstyle.apa",
                  "help_code": "analysis.help.p_apa"
                },
                {
                  "value": "nejm",
                  "label_code": "analysis.pstyle.nejm",
                  "help_code": "analysis.help.p_nejm"
                }
              ],
              "glossary_codes": [
                "stats.p_value",
                "stats.significance_stars"
              ]
            },
            {
              "id": "analysis-p-digits",
              "key": "p_digits",
              "type": "number",
              "label_code": "analysis.ctrl.p_digits",
              "help_code": "analysis.help.p_digits",
              "default": 4,
              "min": 1,
              "max": 15,
              "step": 1
            }
          ]
        },
        {
          "id": "report",
          "label_code": "analysis.tab.report",
          "help_code": "analysis.help.tab.report",
          "controls": [
            {
              "id": "analysis-figure-type",
              "key": "figure_type",
              "type": "figure_picker",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.figure.none",
                  "help_code": "analysis.figure.none_help"
                },
                {
                  "value": "boxplot",
                  "label_code": "analysis.figure.boxplot",
                  "help_code": "analysis.figure.boxplot_help"
                },
                {
                  "value": "line_chart",
                  "label_code": "analysis.figure.line_chart",
                  "help_code": "analysis.figure.line_chart_help"
                }
              ],
              "glossary_codes": [
                "analysis.figure.boxplot",
                "analysis.figure.line_chart",
                "analysis.figure.method"
              ]
            },
            {
              "id": "analysis-figure-params",
              "key": "__figure_params__",
              "type": "figure_params",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": ""
            },
            {
              "id": "analysis-group-by",
              "key": "group_by",
              "type": "select",
              "label_code": "analysis.ctrl.group_by",
              "help_code": "analysis.help.group_by",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.opt.group_by_group",
                  "help_code": "analysis.help.group_by"
                },
                {
                  "value": "group,sample",
                  "label_code": "analysis.opt.group_by_sample",
                  "help_code": "analysis.help.group_by"
                }
              ]
            }
          ]
        }
      ],
      "glossary_codes": [
        "stats.dose_response",
        "stats.ec50",
        "stats.confidence_interval"
      ],
      "param_keys": [
        "alpha",
        "confidence",
        "control",
        "equal_var",
        "figure",
        "figure_type",
        "group_by",
        "model",
        "p_digits",
        "p_style",
        "reference",
        "series",
        "test",
        "timeout"
      ]
    },
    "probit": {
      "tabs": [
        {
          "id": "design",
          "label_code": "analysis.tab.design",
          "help_code": "analysis.help.tab.design",
          "controls": [
            {
              "type": "static",
              "text_code": "analysis.l753_0",
              "static_kind": "message"
            }
          ]
        },
        {
          "id": "options",
          "label_code": "analysis.tab.options",
          "help_code": "analysis.help.tab.options",
          "controls": [
            {
              "id": "analysis-confidence",
              "key": "confidence",
              "type": "number",
              "label_code": "analysis.ctrl.confidence",
              "help_code": "analysis.help.confidence",
              "default": 95,
              "min": 50,
              "max": 99.9,
              "step": 0.1,
              "hint_code": "analysis.l1316_0",
              "glossary_codes": [
                "stats.confidence_level",
                "stats.confidence_interval"
              ]
            },
            {
              "id": "analysis-p-style",
              "key": "p_style",
              "type": "select",
              "label_code": "analysis.ctrl.p_style",
              "help_code": "analysis.help.p_style",
              "default": "gp",
              "options": [
                {
                  "value": "gp",
                  "label_code": "analysis.pstyle.gp",
                  "help_code": "analysis.help.p_gp"
                },
                {
                  "value": "apa",
                  "label_code": "analysis.pstyle.apa",
                  "help_code": "analysis.help.p_apa"
                },
                {
                  "value": "nejm",
                  "label_code": "analysis.pstyle.nejm",
                  "help_code": "analysis.help.p_nejm"
                }
              ],
              "glossary_codes": [
                "stats.p_value",
                "stats.significance_stars"
              ]
            },
            {
              "id": "analysis-p-digits",
              "key": "p_digits",
              "type": "number",
              "label_code": "analysis.ctrl.p_digits",
              "help_code": "analysis.help.p_digits",
              "default": 4,
              "min": 1,
              "max": 15,
              "step": 1
            }
          ]
        },
        {
          "id": "report",
          "label_code": "analysis.tab.report",
          "help_code": "analysis.help.tab.report",
          "controls": [
            {
              "id": "analysis-figure-type",
              "key": "figure_type",
              "type": "figure_picker",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.figure.none",
                  "help_code": "analysis.figure.none_help"
                },
                {
                  "value": "boxplot",
                  "label_code": "analysis.figure.boxplot",
                  "help_code": "analysis.figure.boxplot_help"
                },
                {
                  "value": "line_chart",
                  "label_code": "analysis.figure.line_chart",
                  "help_code": "analysis.figure.line_chart_help"
                }
              ],
              "glossary_codes": [
                "analysis.figure.boxplot",
                "analysis.figure.line_chart",
                "analysis.figure.method"
              ]
            },
            {
              "id": "analysis-figure-params",
              "key": "__figure_params__",
              "type": "figure_params",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": ""
            },
            {
              "id": "analysis-group-by",
              "key": "group_by",
              "type": "select",
              "label_code": "analysis.ctrl.group_by",
              "help_code": "analysis.help.group_by",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.opt.group_by_group",
                  "help_code": "analysis.help.group_by"
                },
                {
                  "value": "group,sample",
                  "label_code": "analysis.opt.group_by_sample",
                  "help_code": "analysis.help.group_by"
                }
              ]
            }
          ]
        }
      ],
      "glossary_codes": [
        "stats.dose_response",
        "stats.ec50",
        "stats.confidence_interval"
      ],
      "param_keys": [
        "alpha",
        "confidence",
        "control",
        "dose_column",
        "equal_var",
        "figure",
        "figure_type",
        "group_by",
        "level",
        "log_base",
        "ndead_series",
        "ntested_constant",
        "ntested_series",
        "p_digits",
        "p_style",
        "series",
        "test",
        "timeout"
      ]
    },
    "spss_probit": {
      "tabs": [
        {
          "id": "design",
          "label_code": "analysis.tab.design",
          "help_code": "analysis.help.tab.design",
          "controls": [
            {
              "type": "static",
              "text_code": "analysis.l753_0",
              "static_kind": "message"
            }
          ]
        },
        {
          "id": "options",
          "label_code": "analysis.tab.options",
          "help_code": "analysis.help.tab.options",
          "controls": [
            {
              "id": "analysis-confidence",
              "key": "confidence",
              "type": "number",
              "label_code": "analysis.ctrl.confidence",
              "help_code": "analysis.help.confidence",
              "default": 95,
              "min": 50,
              "max": 99.9,
              "step": 0.1,
              "hint_code": "analysis.l1316_0",
              "glossary_codes": [
                "stats.confidence_level",
                "stats.confidence_interval"
              ]
            },
            {
              "id": "analysis-p-style",
              "key": "p_style",
              "type": "select",
              "label_code": "analysis.ctrl.p_style",
              "help_code": "analysis.help.p_style",
              "default": "gp",
              "options": [
                {
                  "value": "gp",
                  "label_code": "analysis.pstyle.gp",
                  "help_code": "analysis.help.p_gp"
                },
                {
                  "value": "apa",
                  "label_code": "analysis.pstyle.apa",
                  "help_code": "analysis.help.p_apa"
                },
                {
                  "value": "nejm",
                  "label_code": "analysis.pstyle.nejm",
                  "help_code": "analysis.help.p_nejm"
                }
              ],
              "glossary_codes": [
                "stats.p_value",
                "stats.significance_stars"
              ]
            },
            {
              "id": "analysis-p-digits",
              "key": "p_digits",
              "type": "number",
              "label_code": "analysis.ctrl.p_digits",
              "help_code": "analysis.help.p_digits",
              "default": 4,
              "min": 1,
              "max": 15,
              "step": 1
            },
            {
              "id": "analysis-ndead-series",
              "key": "ndead_series",
              "type": "text",
              "label_code": "analysis.ctrl.ndead_series",
              "help_code": "analysis.help.ndead_series",
              "default": "死亡数"
            },
            {
              "id": "analysis-ntested-series",
              "key": "ntested_series",
              "type": "text",
              "label_code": "analysis.ctrl.ntested_series",
              "help_code": "analysis.help.ntested_series",
              "default": "受试数"
            },
            {
              "id": "analysis-ntested-constant",
              "key": "ntested_constant",
              "type": "number",
              "label_code": "analysis.ctrl.ntested_constant",
              "help_code": "analysis.help.ntested_constant",
              "min": 1,
              "step": 1
            },
            {
              "id": "analysis-dose-column",
              "key": "dose_column",
              "type": "select",
              "label_code": "analysis.ctrl.dose_column",
              "help_code": "analysis.help.dose_column",
              "default": "group",
              "values": [
                "group",
                "sample"
              ],
              "options": [
                {
                  "value": "group",
                  "label_code": "analysis.opt.dose_column_group",
                  "help_code": "analysis.help.dose_column"
                },
                {
                  "value": "sample",
                  "label_code": "analysis.opt.dose_column_sample",
                  "help_code": "analysis.help.dose_column"
                }
              ]
            },
            {
              "id": "analysis-log-base",
              "key": "log_base",
              "type": "select",
              "label_code": "analysis.ctrl.log_base",
              "help_code": "analysis.help.log_base",
              "default": "10",
              "values": [
                "10",
                "e"
              ],
              "options": [
                {
                  "value": "10",
                  "label_code": "analysis.opt.log_base_10",
                  "help_code": "analysis.help.log_base"
                },
                {
                  "value": "e",
                  "label_code": "analysis.opt.log_base_e",
                  "help_code": "analysis.help.log_base"
                }
              ]
            },
            {
              "id": "analysis-level",
              "key": "level",
              "type": "number",
              "label_code": "analysis.ctrl.level",
              "help_code": "analysis.help.level",
              "default": 0.5,
              "min": 0.01,
              "max": 0.99,
              "step": 0.05
            },
            {
              "id": "analysis-timeout",
              "key": "timeout",
              "type": "number",
              "label_code": "analysis.ctrl.timeout",
              "help_code": "analysis.help.timeout",
              "default": 180,
              "min": 1,
              "max": 600,
              "step": 10
            }
          ]
        },
        {
          "id": "report",
          "label_code": "analysis.tab.report",
          "help_code": "analysis.help.tab.report",
          "controls": [
            {
              "id": "analysis-probit-figure",
              "key": "figure",
              "type": "checkbox",
              "label_code": "analysis.ctrl.probit_figure",
              "help_code": "analysis.help.probit_figure",
              "default": true
            },
            {
              "id": "analysis-figure-type",
              "key": "figure_type",
              "type": "figure_picker",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.figure.none",
                  "help_code": "analysis.figure.none_help"
                },
                {
                  "value": "boxplot",
                  "label_code": "analysis.figure.boxplot",
                  "help_code": "analysis.figure.boxplot_help"
                },
                {
                  "value": "line_chart",
                  "label_code": "analysis.figure.line_chart",
                  "help_code": "analysis.figure.line_chart_help"
                }
              ],
              "glossary_codes": [
                "analysis.figure.boxplot",
                "analysis.figure.line_chart",
                "analysis.figure.method"
              ]
            },
            {
              "id": "analysis-figure-params",
              "key": "__figure_params__",
              "type": "figure_params",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": ""
            },
            {
              "id": "analysis-group-by",
              "key": "group_by",
              "type": "select",
              "label_code": "analysis.ctrl.group_by",
              "help_code": "analysis.help.group_by",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.opt.group_by_group",
                  "help_code": "analysis.help.group_by"
                },
                {
                  "value": "group,sample",
                  "label_code": "analysis.opt.group_by_sample",
                  "help_code": "analysis.help.group_by"
                }
              ]
            }
          ]
        }
      ],
      "probit_params": true,
      "glossary_codes": [
        "stats.dose_response",
        "stats.ec50",
        "stats.confidence_interval"
      ],
      "param_keys": [
        "alpha",
        "confidence",
        "control",
        "dose_column",
        "equal_var",
        "figure",
        "figure_type",
        "group_by",
        "level",
        "log_base",
        "ndead_series",
        "ntested_constant",
        "ntested_series",
        "p_digits",
        "p_style",
        "series",
        "test",
        "timeout"
      ]
    },
    "qpcr_figures": {
      "tabs": [
        {
          "id": "design",
          "label_code": "analysis.tab.design",
          "help_code": "analysis.help.tab.design",
          "controls": [
            {
              "type": "static",
              "text_code": "analysis.l753_0",
              "static_kind": "message"
            }
          ]
        },
        {
          "id": "options",
          "label_code": "analysis.tab.options",
          "help_code": "analysis.help.tab.options",
          "controls": [
            {
              "id": "analysis-confidence",
              "key": "confidence",
              "type": "number",
              "label_code": "analysis.ctrl.confidence",
              "help_code": "analysis.help.confidence",
              "default": 95,
              "min": 50,
              "max": 99.9,
              "step": 0.1,
              "hint_code": "analysis.l1316_0",
              "glossary_codes": [
                "stats.confidence_level",
                "stats.confidence_interval"
              ]
            },
            {
              "id": "analysis-p-style",
              "key": "p_style",
              "type": "select",
              "label_code": "analysis.ctrl.p_style",
              "help_code": "analysis.help.p_style",
              "default": "gp",
              "options": [
                {
                  "value": "gp",
                  "label_code": "analysis.pstyle.gp",
                  "help_code": "analysis.help.p_gp"
                },
                {
                  "value": "apa",
                  "label_code": "analysis.pstyle.apa",
                  "help_code": "analysis.help.p_apa"
                },
                {
                  "value": "nejm",
                  "label_code": "analysis.pstyle.nejm",
                  "help_code": "analysis.help.p_nejm"
                }
              ],
              "glossary_codes": [
                "stats.p_value",
                "stats.significance_stars"
              ]
            },
            {
              "id": "analysis-p-digits",
              "key": "p_digits",
              "type": "number",
              "label_code": "analysis.ctrl.p_digits",
              "help_code": "analysis.help.p_digits",
              "default": 4,
              "min": 1,
              "max": 15,
              "step": 1
            }
          ]
        },
        {
          "id": "report",
          "label_code": "analysis.tab.report",
          "help_code": "analysis.help.tab.report",
          "controls": [
            {
              "id": "analysis-figure-type",
              "key": "figure_type",
              "type": "figure_picker",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.figure.none",
                  "help_code": "analysis.figure.none_help"
                },
                {
                  "value": "boxplot",
                  "label_code": "analysis.figure.boxplot",
                  "help_code": "analysis.figure.boxplot_help"
                },
                {
                  "value": "line_chart",
                  "label_code": "analysis.figure.line_chart",
                  "help_code": "analysis.figure.line_chart_help"
                }
              ],
              "glossary_codes": [
                "analysis.figure.boxplot",
                "analysis.figure.line_chart",
                "analysis.figure.method"
              ]
            },
            {
              "id": "analysis-figure-params",
              "key": "__figure_params__",
              "type": "figure_params",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": ""
            },
            {
              "id": "analysis-group-by",
              "key": "group_by",
              "type": "select",
              "label_code": "analysis.ctrl.group_by",
              "help_code": "analysis.help.group_by",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.opt.group_by_group",
                  "help_code": "analysis.help.group_by"
                },
                {
                  "value": "group,sample",
                  "label_code": "analysis.opt.group_by_sample",
                  "help_code": "analysis.help.group_by"
                }
              ]
            }
          ]
        }
      ],
      "glossary_codes": [],
      "param_keys": [
        "alpha",
        "confidence",
        "control",
        "equal_var",
        "figure",
        "figure_type",
        "group_by",
        "p_digits",
        "p_style",
        "raw_files",
        "series",
        "test",
        "timeout"
      ]
    },
    "boxplot": {
      "tabs": [
        {
          "id": "design",
          "label_code": "analysis.tab.design",
          "help_code": "analysis.help.tab.design",
          "controls": [
            {
              "id": "analysis-overlay-points",
              "key": "overlay_points",
              "type": "checkbox",
              "label_code": "analysis.ctrl.overlay_points",
              "help_code": "analysis.help.overlay_points",
              "default": false,
              "glossary_codes": [
                "analysis.plot.overlay"
              ]
            },
            {
              "id": "analysis-show-outliers",
              "key": "show_outliers",
              "type": "checkbox",
              "label_code": "analysis.ctrl.show_outliers",
              "help_code": "analysis.help.show_outliers",
              "default": true,
              "glossary_codes": [
                "analysis.plot.outliers"
              ]
            },
            {
              "id": "analysis-title",
              "key": "title",
              "type": "text",
              "label_code": "analysis.ctrl.title",
              "help_code": "analysis.help.title",
              "default": "",
              "placeholder_code": "analysis.placeholder.title"
            },
            {
              "id": "analysis-ylabel",
              "key": "ylabel",
              "type": "text",
              "label_code": "analysis.ctrl.ylabel",
              "help_code": "analysis.help.ylabel",
              "default": "",
              "placeholder_code": "analysis.placeholder.ylabel"
            }
          ]
        },
        {
          "id": "options",
          "label_code": "analysis.tab.options",
          "help_code": "analysis.help.tab.options",
          "controls": [
            {
              "id": "analysis-confidence",
              "key": "confidence",
              "type": "number",
              "label_code": "analysis.ctrl.confidence",
              "help_code": "analysis.help.confidence",
              "default": 95,
              "min": 50,
              "max": 99.9,
              "step": 0.1,
              "hint_code": "analysis.l1316_0",
              "glossary_codes": [
                "stats.confidence_level",
                "stats.confidence_interval"
              ]
            },
            {
              "id": "analysis-p-style",
              "key": "p_style",
              "type": "select",
              "label_code": "analysis.ctrl.p_style",
              "help_code": "analysis.help.p_style",
              "default": "gp",
              "options": [
                {
                  "value": "gp",
                  "label_code": "analysis.pstyle.gp",
                  "help_code": "analysis.help.p_gp"
                },
                {
                  "value": "apa",
                  "label_code": "analysis.pstyle.apa",
                  "help_code": "analysis.help.p_apa"
                },
                {
                  "value": "nejm",
                  "label_code": "analysis.pstyle.nejm",
                  "help_code": "analysis.help.p_nejm"
                }
              ],
              "glossary_codes": [
                "stats.p_value",
                "stats.significance_stars"
              ]
            },
            {
              "id": "analysis-p-digits",
              "key": "p_digits",
              "type": "number",
              "label_code": "analysis.ctrl.p_digits",
              "help_code": "analysis.help.p_digits",
              "default": 4,
              "min": 1,
              "max": 15,
              "step": 1
            }
          ]
        },
        {
          "id": "report",
          "label_code": "analysis.tab.report",
          "help_code": "analysis.help.tab.report",
          "controls": [
            {
              "id": "analysis-figure-type",
              "key": "figure_type",
              "type": "figure_picker",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.figure.none",
                  "help_code": "analysis.figure.none_help"
                },
                {
                  "value": "boxplot",
                  "label_code": "analysis.figure.boxplot",
                  "help_code": "analysis.figure.boxplot_help"
                },
                {
                  "value": "line_chart",
                  "label_code": "analysis.figure.line_chart",
                  "help_code": "analysis.figure.line_chart_help"
                }
              ],
              "glossary_codes": [
                "analysis.figure.boxplot",
                "analysis.figure.line_chart",
                "analysis.figure.method"
              ]
            },
            {
              "id": "analysis-figure-params",
              "key": "__figure_params__",
              "type": "figure_params",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": ""
            },
            {
              "id": "analysis-group-by",
              "key": "group_by",
              "type": "select",
              "label_code": "analysis.ctrl.group_by",
              "help_code": "analysis.help.group_by",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.opt.group_by_group",
                  "help_code": "analysis.help.group_by"
                },
                {
                  "value": "group,sample",
                  "label_code": "analysis.opt.group_by_sample",
                  "help_code": "analysis.help.group_by"
                }
              ]
            }
          ]
        }
      ],
      "glossary_codes": [
        "analysis.plot.overlay",
        "analysis.plot.outliers"
      ],
      "param_keys": [
        "alpha",
        "confidence",
        "control",
        "equal_var",
        "figure",
        "figure_type",
        "group_by",
        "overlay_points",
        "p_digits",
        "p_style",
        "series",
        "show_outliers",
        "test",
        "timeout",
        "title",
        "ylabel"
      ]
    },
    "line_chart": {
      "tabs": [
        {
          "id": "design",
          "label_code": "analysis.tab.design",
          "help_code": "analysis.help.tab.design",
          "controls": [
            {
              "id": "analysis-plot-x",
              "key": "plot_x",
              "type": "select",
              "label_code": "analysis.ctrl.plot_x",
              "help_code": "analysis.help.plot_x",
              "default": "group",
              "options": [
                {
                  "value": "group",
                  "label_code": "analysis.plot.x.group",
                  "help_code": "analysis.help.plot_x"
                },
                {
                  "value": "sample",
                  "label_code": "analysis.plot.x.sample",
                  "help_code": "analysis.help.plot_x"
                }
              ],
              "glossary_codes": [
                "analysis.plot.x"
              ]
            },
            {
              "id": "analysis-error",
              "key": "error",
              "type": "select",
              "label_code": "analysis.ctrl.error",
              "help_code": "analysis.help.error",
              "default": "sd",
              "options": [
                {
                  "value": "sd",
                  "label_code": "analysis.plot.error.sd",
                  "help_code": "analysis.help.error_sd"
                },
                {
                  "value": "sem",
                  "label_code": "analysis.plot.error.sem",
                  "help_code": "analysis.help.error_sem"
                },
                {
                  "value": "none",
                  "label_code": "analysis.plot.error.none",
                  "help_code": "analysis.help.error_none"
                }
              ],
              "glossary_codes": [
                "analysis.plot.error"
              ]
            },
            {
              "id": "analysis-overlay-points",
              "key": "overlay_points",
              "type": "checkbox",
              "label_code": "analysis.ctrl.overlay_points",
              "help_code": "analysis.help.overlay_points",
              "default": false,
              "glossary_codes": [
                "analysis.plot.overlay"
              ]
            },
            {
              "id": "analysis-title",
              "key": "title",
              "type": "text",
              "label_code": "analysis.ctrl.title",
              "help_code": "analysis.help.title",
              "default": "",
              "placeholder_code": "analysis.placeholder.title"
            },
            {
              "id": "analysis-ylabel",
              "key": "ylabel",
              "type": "text",
              "label_code": "analysis.ctrl.ylabel",
              "help_code": "analysis.help.ylabel",
              "default": "",
              "placeholder_code": "analysis.placeholder.ylabel"
            }
          ]
        },
        {
          "id": "options",
          "label_code": "analysis.tab.options",
          "help_code": "analysis.help.tab.options",
          "controls": [
            {
              "id": "analysis-confidence",
              "key": "confidence",
              "type": "number",
              "label_code": "analysis.ctrl.confidence",
              "help_code": "analysis.help.confidence",
              "default": 95,
              "min": 50,
              "max": 99.9,
              "step": 0.1,
              "hint_code": "analysis.l1316_0",
              "glossary_codes": [
                "stats.confidence_level",
                "stats.confidence_interval"
              ]
            },
            {
              "id": "analysis-p-style",
              "key": "p_style",
              "type": "select",
              "label_code": "analysis.ctrl.p_style",
              "help_code": "analysis.help.p_style",
              "default": "gp",
              "options": [
                {
                  "value": "gp",
                  "label_code": "analysis.pstyle.gp",
                  "help_code": "analysis.help.p_gp"
                },
                {
                  "value": "apa",
                  "label_code": "analysis.pstyle.apa",
                  "help_code": "analysis.help.p_apa"
                },
                {
                  "value": "nejm",
                  "label_code": "analysis.pstyle.nejm",
                  "help_code": "analysis.help.p_nejm"
                }
              ],
              "glossary_codes": [
                "stats.p_value",
                "stats.significance_stars"
              ]
            },
            {
              "id": "analysis-p-digits",
              "key": "p_digits",
              "type": "number",
              "label_code": "analysis.ctrl.p_digits",
              "help_code": "analysis.help.p_digits",
              "default": 4,
              "min": 1,
              "max": 15,
              "step": 1
            }
          ]
        },
        {
          "id": "report",
          "label_code": "analysis.tab.report",
          "help_code": "analysis.help.tab.report",
          "controls": [
            {
              "id": "analysis-figure-type",
              "key": "figure_type",
              "type": "figure_picker",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.figure.none",
                  "help_code": "analysis.figure.none_help"
                },
                {
                  "value": "boxplot",
                  "label_code": "analysis.figure.boxplot",
                  "help_code": "analysis.figure.boxplot_help"
                },
                {
                  "value": "line_chart",
                  "label_code": "analysis.figure.line_chart",
                  "help_code": "analysis.figure.line_chart_help"
                }
              ],
              "glossary_codes": [
                "analysis.figure.boxplot",
                "analysis.figure.line_chart",
                "analysis.figure.method"
              ]
            },
            {
              "id": "analysis-figure-params",
              "key": "__figure_params__",
              "type": "figure_params",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": ""
            },
            {
              "id": "analysis-group-by",
              "key": "group_by",
              "type": "select",
              "label_code": "analysis.ctrl.group_by",
              "help_code": "analysis.help.group_by",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.opt.group_by_group",
                  "help_code": "analysis.help.group_by"
                },
                {
                  "value": "group,sample",
                  "label_code": "analysis.opt.group_by_sample",
                  "help_code": "analysis.help.group_by"
                }
              ]
            }
          ]
        }
      ],
      "glossary_codes": [
        "analysis.plot.x",
        "analysis.plot.error",
        "analysis.plot.overlay"
      ],
      "param_keys": [
        "alpha",
        "confidence",
        "control",
        "equal_var",
        "error",
        "figure",
        "figure_type",
        "group_by",
        "overlay_points",
        "p_digits",
        "p_style",
        "plot_x",
        "series",
        "test",
        "timeout",
        "title",
        "x",
        "ylabel"
      ]
    },
    "one_sample_test": {
      "tabs": [
        {
          "id": "design",
          "label_code": "analysis.tab.design",
          "help_code": "analysis.help.tab.design",
          "controls": [
            {
              "id": "analysis-test",
              "key": "test",
              "type": "select",
              "label_code": "analysis.ctrl.test",
              "help_code": "analysis.help.one_sample_test",
              "default": "t",
              "options_from": "analysis.test.one_sample_test",
              "values": [
                "t",
                "wilcoxon"
              ],
              "option_help": {
                "t": "stats.one_sample_t",
                "wilcoxon": "stats.wilcoxon"
              },
              "glossary_codes": [
                "stats.one_sample_t",
                "stats.wilcoxon"
              ]
            },
            {
              "id": "analysis-pop-mean",
              "key": "pop_mean",
              "type": "number",
              "label_code": "analysis.ctrl.pop_mean",
              "help_code": "analysis.help.pop_mean",
              "default": 0,
              "step": 0.01,
              "glossary_codes": [
                "stats.one_sample_t"
              ]
            },
            {
              "type": "static",
              "text_code": "analysis.notes.one_sample_approx",
              "static_kind": "message"
            }
          ]
        },
        {
          "id": "options",
          "label_code": "analysis.tab.options",
          "help_code": "analysis.help.tab.options",
          "controls": [
            {
              "id": "analysis-confidence",
              "key": "confidence",
              "type": "number",
              "label_code": "analysis.ctrl.confidence",
              "help_code": "analysis.help.confidence",
              "default": 95,
              "min": 50,
              "max": 99.9,
              "step": 0.1,
              "hint_code": "analysis.l1316_0",
              "glossary_codes": [
                "stats.confidence_level",
                "stats.confidence_interval"
              ]
            },
            {
              "id": "analysis-p-style",
              "key": "p_style",
              "type": "select",
              "label_code": "analysis.ctrl.p_style",
              "help_code": "analysis.help.p_style",
              "default": "gp",
              "options": [
                {
                  "value": "gp",
                  "label_code": "analysis.pstyle.gp",
                  "help_code": "analysis.help.p_gp"
                },
                {
                  "value": "apa",
                  "label_code": "analysis.pstyle.apa",
                  "help_code": "analysis.help.p_apa"
                },
                {
                  "value": "nejm",
                  "label_code": "analysis.pstyle.nejm",
                  "help_code": "analysis.help.p_nejm"
                }
              ],
              "glossary_codes": [
                "stats.p_value",
                "stats.significance_stars"
              ]
            },
            {
              "id": "analysis-p-digits",
              "key": "p_digits",
              "type": "number",
              "label_code": "analysis.ctrl.p_digits",
              "help_code": "analysis.help.p_digits",
              "default": 4,
              "min": 1,
              "max": 15,
              "step": 1
            },
            {
              "id": "analysis-alternative",
              "key": "alternative",
              "type": "select",
              "label_code": "analysis.ctrl.alternative",
              "help_code": "analysis.help.alternative",
              "default": "two-sided",
              "options_from": "analysis.opt.alternative",
              "values": [
                "two-sided",
                "less",
                "greater"
              ],
              "option_help": {
                "two-sided": "analysis.opt.alt_two_sided",
                "less": "analysis.opt.alt_less",
                "greater": "analysis.opt.alt_greater"
              },
              "glossary_codes": [
                "stats.alternative",
                "stats.p_value"
              ]
            },
            {
              "id": "analysis-effect-sizes",
              "key": "effect_sizes",
              "type": "checkbox",
              "label_code": "analysis.ctrl.effect_sizes",
              "help_code": "analysis.help.effect_sizes",
              "default": false,
              "glossary_codes": [
                "stats.effect_size",
                "stats.cohens_d",
                "stats.hedges_g",
                "stats.glass_delta"
              ]
            },
            {
              "id": "analysis-aicc",
              "key": "aicc",
              "type": "checkbox",
              "label_code": "analysis.ctrl.aicc",
              "help_code": "analysis.help.aicc",
              "default": false,
              "glossary_codes": [
                "stats.aicc"
              ]
            },
            {
              "type": "static",
              "text_code": "analysis.notes.t_test_approx",
              "static_kind": "message"
            },
            {
              "type": "static",
              "text_code": "analysis.notes.aicc_approx",
              "static_kind": "message"
            }
          ]
        },
        {
          "id": "residuals",
          "label_code": "analysis.tab.residuals",
          "help_code": "analysis.help.tab.residuals",
          "controls": [
            {
              "id": "analysis-residuals",
              "key": "residuals",
              "type": "checkbox",
              "label_code": "analysis.ctrl.residuals",
              "help_code": "analysis.help.residuals",
              "default": false,
              "glossary_codes": [
                "stats.residual"
              ]
            },
            {
              "id": "analysis-residual-heteroscedastic",
              "key": "residual_heteroscedastic",
              "type": "checkbox",
              "label_code": "analysis.ctrl.residual_hetero",
              "help_code": "analysis.help.residual_hetero",
              "default": true,
              "glossary_codes": [
                "stats.brown_forsythe",
                "stats.bartlett"
              ]
            },
            {
              "id": "analysis-residual-normality",
              "key": "residual_normality",
              "type": "checkbox",
              "label_code": "analysis.ctrl.residual_normality",
              "help_code": "analysis.help.residual_normality",
              "default": false,
              "glossary_codes": [
                "stats.normality",
                "stats.dagostino",
                "stats.anderson_darling",
                "stats.shapiro",
                "stats.kolmogorov_smirnov"
              ]
            },
            {
              "type": "static",
              "text_code": "analysis.notes.residual_approx",
              "static_kind": "message"
            }
          ]
        },
        {
          "id": "report",
          "label_code": "analysis.tab.report",
          "help_code": "analysis.help.tab.report",
          "controls": [
            {
              "id": "analysis-figure-type",
              "key": "figure_type",
              "type": "figure_picker",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.figure.none",
                  "help_code": "analysis.figure.none_help"
                },
                {
                  "value": "boxplot",
                  "label_code": "analysis.figure.boxplot",
                  "help_code": "analysis.figure.boxplot_help"
                },
                {
                  "value": "line_chart",
                  "label_code": "analysis.figure.line_chart",
                  "help_code": "analysis.figure.line_chart_help"
                }
              ],
              "glossary_codes": [
                "analysis.figure.boxplot",
                "analysis.figure.line_chart",
                "analysis.figure.method"
              ]
            },
            {
              "id": "analysis-figure-params",
              "key": "__figure_params__",
              "type": "figure_params",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": ""
            },
            {
              "id": "analysis-group-by",
              "key": "group_by",
              "type": "select",
              "label_code": "analysis.ctrl.group_by",
              "help_code": "analysis.help.group_by",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.opt.group_by_group",
                  "help_code": "analysis.help.group_by"
                },
                {
                  "value": "group,sample",
                  "label_code": "analysis.opt.group_by_sample",
                  "help_code": "analysis.help.group_by"
                }
              ]
            }
          ]
        }
      ],
      "glossary_codes": [
        "stats.one_sample_t",
        "stats.wilcoxon",
        "stats.alternative",
        "stats.p_value",
        "stats.significance_stars",
        "stats.confidence_level",
        "stats.confidence_interval",
        "stats.effect_size",
        "stats.cohens_d",
        "stats.hedges_g",
        "stats.aicc",
        "stats.residual",
        "stats.brown_forsythe",
        "stats.dagostino",
        "stats.anderson_darling",
        "stats.shapiro",
        "stats.kolmogorov_smirnov"
      ],
      "param_keys": [
        "aicc",
        "alpha",
        "alternative",
        "confidence",
        "effect_sizes",
        "figure",
        "figure_type",
        "group_by",
        "p_digits",
        "p_style",
        "pop_mean",
        "residual_diagnostics",
        "residual_heteroscedastic",
        "residual_normality",
        "residuals",
        "series",
        "test",
        "timeout"
      ]
    },
    "correlation": {
      "tabs": [
        {
          "id": "design",
          "label_code": "analysis.tab.design",
          "help_code": "analysis.help.tab.design",
          "controls": [
            {
              "id": "analysis-correlation-method",
              "key": "test",
              "type": "select",
              "label_code": "analysis.ctrl.correlation_method",
              "help_code": "analysis.help.correlation_method",
              "default": "pearson",
              "options_from": "analysis.test.correlation",
              "values": [
                "pearson",
                "spearman"
              ],
              "option_help": {
                "pearson": "stats.pearson_correlation",
                "spearman": "stats.spearman_correlation"
              },
              "glossary_codes": [
                "stats.pearson_correlation",
                "stats.spearman_correlation"
              ]
            },
            {
              "id": "analysis-variables",
              "key": "variables",
              "type": "multi_select",
              "label_code": "analysis.ctrl.variables",
              "help_code": "analysis.help.variables",
              "default": [],
              "dynamic_options": "series",
              "glossary_codes": []
            },
            {
              "id": "analysis-contingency-alternative",
              "key": "alternative",
              "type": "select",
              "label_code": "analysis.ctrl.alternative",
              "help_code": "analysis.help.alternative",
              "default": "two-sided",
              "options_from": "analysis.opt.alternative",
              "values": [
                "two-sided",
                "less",
                "greater"
              ],
              "option_help": {
                "two-sided": "analysis.opt.alt_two_sided",
                "less": "analysis.opt.alt_less",
                "greater": "analysis.opt.alt_greater"
              },
              "glossary_codes": [
                "stats.alternative",
                "stats.p_value"
              ]
            },
            {
              "id": "analysis-exclude-incomplete",
              "key": "exclude_incomplete",
              "type": "checkbox",
              "label_code": "analysis.ctrl.exclude_incomplete",
              "help_code": "analysis.help.exclude_incomplete",
              "default": true,
              "glossary_codes": [
                "stats.correlation"
              ]
            },
            {
              "type": "static",
              "text_code": "analysis.notes.correlation_approx",
              "static_kind": "message"
            }
          ]
        },
        {
          "id": "options",
          "label_code": "analysis.tab.options",
          "help_code": "analysis.help.tab.options",
          "controls": [
            {
              "id": "analysis-confidence",
              "key": "confidence",
              "type": "number",
              "label_code": "analysis.ctrl.confidence",
              "help_code": "analysis.help.confidence",
              "default": 95,
              "min": 50,
              "max": 99.9,
              "step": 0.1,
              "hint_code": "analysis.l1316_0",
              "glossary_codes": [
                "stats.confidence_level",
                "stats.confidence_interval"
              ]
            },
            {
              "id": "analysis-p-style",
              "key": "p_style",
              "type": "select",
              "label_code": "analysis.ctrl.p_style",
              "help_code": "analysis.help.p_style",
              "default": "gp",
              "options": [
                {
                  "value": "gp",
                  "label_code": "analysis.pstyle.gp",
                  "help_code": "analysis.help.p_gp"
                },
                {
                  "value": "apa",
                  "label_code": "analysis.pstyle.apa",
                  "help_code": "analysis.help.p_apa"
                },
                {
                  "value": "nejm",
                  "label_code": "analysis.pstyle.nejm",
                  "help_code": "analysis.help.p_nejm"
                }
              ],
              "glossary_codes": [
                "stats.p_value",
                "stats.significance_stars"
              ]
            },
            {
              "id": "analysis-p-digits",
              "key": "p_digits",
              "type": "number",
              "label_code": "analysis.ctrl.p_digits",
              "help_code": "analysis.help.p_digits",
              "default": 4,
              "min": 1,
              "max": 15,
              "step": 1
            }
          ]
        },
        {
          "id": "report",
          "label_code": "analysis.tab.report",
          "help_code": "analysis.help.tab.report",
          "controls": [
            {
              "id": "analysis-figure-type",
              "key": "figure_type",
              "type": "figure_picker",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.figure.none",
                  "help_code": "analysis.figure.none_help"
                },
                {
                  "value": "boxplot",
                  "label_code": "analysis.figure.boxplot",
                  "help_code": "analysis.figure.boxplot_help"
                },
                {
                  "value": "line_chart",
                  "label_code": "analysis.figure.line_chart",
                  "help_code": "analysis.figure.line_chart_help"
                }
              ],
              "glossary_codes": [
                "analysis.figure.boxplot",
                "analysis.figure.line_chart",
                "analysis.figure.method"
              ]
            },
            {
              "id": "analysis-figure-params",
              "key": "__figure_params__",
              "type": "figure_params",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": ""
            },
            {
              "id": "analysis-group-by",
              "key": "group_by",
              "type": "select",
              "label_code": "analysis.ctrl.group_by",
              "help_code": "analysis.help.group_by",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.opt.group_by_group",
                  "help_code": "analysis.help.group_by"
                },
                {
                  "value": "group,sample",
                  "label_code": "analysis.opt.group_by_sample",
                  "help_code": "analysis.help.group_by"
                }
              ]
            }
          ]
        }
      ],
      "glossary_codes": [
        "stats.pearson_correlation",
        "stats.spearman_correlation",
        "stats.correlation",
        "stats.alternative",
        "stats.p_value",
        "stats.confidence_level",
        "stats.confidence_interval",
        "stats.significance_stars"
      ],
      "param_keys": [
        "alpha",
        "alternative",
        "confidence",
        "exclude_incomplete",
        "figure",
        "figure_type",
        "group_by",
        "p_digits",
        "p_style",
        "series",
        "test",
        "timeout",
        "variables"
      ]
    },
    "contingency": {
      "tabs": [
        {
          "id": "design",
          "label_code": "analysis.tab.design",
          "help_code": "analysis.help.tab.design",
          "controls": [
            {
              "id": "analysis-test",
              "key": "test",
              "type": "select",
              "label_code": "analysis.ctrl.contingency_test",
              "help_code": "analysis.help.contingency",
              "default": "chi_square",
              "options_from": "analysis.test.contingency",
              "values": [
                "chi_square",
                "fisher"
              ],
              "option_help": {
                "chi_square": "stats.chi_square",
                "fisher": "stats.fisher_exact"
              },
              "glossary_codes": [
                "stats.chi_square",
                "stats.fisher_exact"
              ]
            },
            {
              "id": "analysis-columns",
              "key": "columns",
              "type": "multi_select",
              "label_code": "analysis.ctrl.columns",
              "help_code": "analysis.help.columns",
              "default": [],
              "dynamic_options": "series",
              "glossary_codes": []
            },
            {
              "id": "analysis-correction",
              "key": "correction",
              "type": "checkbox",
              "label_code": "analysis.ctrl.correction",
              "help_code": "analysis.help.correction",
              "default": false,
              "glossary_codes": [
                "stats.chi_square"
              ]
            },
            {
              "id": "analysis-contingency-alternative",
              "key": "alternative",
              "type": "select",
              "label_code": "analysis.ctrl.alternative",
              "help_code": "analysis.help.alternative",
              "default": "two-sided",
              "options_from": "analysis.opt.alternative",
              "values": [
                "two-sided",
                "less",
                "greater"
              ],
              "option_help": {
                "two-sided": "analysis.opt.alt_two_sided",
                "less": "analysis.opt.alt_less",
                "greater": "analysis.opt.alt_greater"
              },
              "glossary_codes": [
                "stats.alternative",
                "stats.p_value"
              ]
            },
            {
              "type": "static",
              "text_code": "analysis.notes.contingency_approx",
              "static_kind": "message"
            }
          ]
        },
        {
          "id": "options",
          "label_code": "analysis.tab.options",
          "help_code": "analysis.help.tab.options",
          "controls": [
            {
              "id": "analysis-confidence",
              "key": "confidence",
              "type": "number",
              "label_code": "analysis.ctrl.confidence",
              "help_code": "analysis.help.confidence",
              "default": 95,
              "min": 50,
              "max": 99.9,
              "step": 0.1,
              "hint_code": "analysis.l1316_0",
              "glossary_codes": [
                "stats.confidence_level",
                "stats.confidence_interval"
              ]
            },
            {
              "id": "analysis-p-style",
              "key": "p_style",
              "type": "select",
              "label_code": "analysis.ctrl.p_style",
              "help_code": "analysis.help.p_style",
              "default": "gp",
              "options": [
                {
                  "value": "gp",
                  "label_code": "analysis.pstyle.gp",
                  "help_code": "analysis.help.p_gp"
                },
                {
                  "value": "apa",
                  "label_code": "analysis.pstyle.apa",
                  "help_code": "analysis.help.p_apa"
                },
                {
                  "value": "nejm",
                  "label_code": "analysis.pstyle.nejm",
                  "help_code": "analysis.help.p_nejm"
                }
              ],
              "glossary_codes": [
                "stats.p_value",
                "stats.significance_stars"
              ]
            },
            {
              "id": "analysis-p-digits",
              "key": "p_digits",
              "type": "number",
              "label_code": "analysis.ctrl.p_digits",
              "help_code": "analysis.help.p_digits",
              "default": 4,
              "min": 1,
              "max": 15,
              "step": 1
            }
          ]
        },
        {
          "id": "report",
          "label_code": "analysis.tab.report",
          "help_code": "analysis.help.tab.report",
          "controls": [
            {
              "id": "analysis-figure-type",
              "key": "figure_type",
              "type": "figure_picker",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.figure.none",
                  "help_code": "analysis.figure.none_help"
                },
                {
                  "value": "boxplot",
                  "label_code": "analysis.figure.boxplot",
                  "help_code": "analysis.figure.boxplot_help"
                },
                {
                  "value": "line_chart",
                  "label_code": "analysis.figure.line_chart",
                  "help_code": "analysis.figure.line_chart_help"
                }
              ],
              "glossary_codes": [
                "analysis.figure.boxplot",
                "analysis.figure.line_chart",
                "analysis.figure.method"
              ]
            },
            {
              "id": "analysis-figure-params",
              "key": "__figure_params__",
              "type": "figure_params",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": ""
            },
            {
              "id": "analysis-group-by",
              "key": "group_by",
              "type": "select",
              "label_code": "analysis.ctrl.group_by",
              "help_code": "analysis.help.group_by",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.opt.group_by_group",
                  "help_code": "analysis.help.group_by"
                },
                {
                  "value": "group,sample",
                  "label_code": "analysis.opt.group_by_sample",
                  "help_code": "analysis.help.group_by"
                }
              ]
            }
          ]
        }
      ],
      "glossary_codes": [
        "stats.chi_square",
        "stats.fisher_exact",
        "stats.alternative",
        "stats.p_value",
        "stats.confidence_level",
        "stats.confidence_interval",
        "stats.significance_stars"
      ],
      "param_keys": [
        "alpha",
        "alternative",
        "columns",
        "confidence",
        "correction",
        "figure",
        "figure_type",
        "group_by",
        "p_digits",
        "p_style",
        "series",
        "test",
        "timeout"
      ]
    },
    "roc_curve": {
      "tabs": [
        {
          "id": "design",
          "label_code": "analysis.tab.design",
          "help_code": "analysis.help.tab.design",
          "controls": [
            {
              "id": "analysis-negative-group",
              "key": "negative_group",
              "type": "text",
              "label_code": "analysis.ctrl.negative_group",
              "help_code": "analysis.help.negative_group",
              "default": "",
              "placeholder_code": "analysis.placeholder.group_auto",
              "glossary_codes": [
                "stats.roc_curve",
                "stats.auc"
              ]
            },
            {
              "id": "analysis-positive-group",
              "key": "positive_group",
              "type": "text",
              "label_code": "analysis.ctrl.positive_group",
              "help_code": "analysis.help.positive_group",
              "default": "",
              "placeholder_code": "analysis.placeholder.group_auto",
              "glossary_codes": [
                "stats.roc_curve",
                "stats.auc"
              ]
            },
            {
              "id": "analysis-report-results-as",
              "key": "report_results_as",
              "type": "select",
              "label_code": "analysis.ctrl.report_results_as",
              "help_code": "analysis.help.report_results_as",
              "default": "percentage",
              "options_from": "analysis.opt.report_results_as",
              "values": [
                "percentage",
                "decimal"
              ],
              "option_help": {
                "percentage": "analysis.opt.report_percentage",
                "decimal": "analysis.opt.report_decimal"
              },
              "glossary_codes": [
                "stats.auc"
              ]
            },
            {
              "id": "analysis-ci-method",
              "key": "ci_method",
              "type": "select",
              "label_code": "analysis.ctrl.ci_method",
              "help_code": "analysis.help.ci_method",
              "default": "wilson_brown",
              "options_from": "analysis.opt.roc_ci_method",
              "values": [
                "wilson_brown",
                "delong",
                "hanley_mcneil"
              ],
              "option_help": {
                "wilson_brown": "analysis.opt.ci_wilson_brown",
                "delong": "analysis.opt.ci_delong",
                "hanley_mcneil": "analysis.opt.ci_hanley_mcneil"
              },
              "glossary_codes": [
                "stats.auc",
                "stats.confidence_interval"
              ]
            },
            {
              "type": "static",
              "text_code": "analysis.notes.roc_approx",
              "static_kind": "message"
            }
          ]
        },
        {
          "id": "options",
          "label_code": "analysis.tab.options",
          "help_code": "analysis.help.tab.options",
          "controls": [
            {
              "id": "analysis-confidence",
              "key": "confidence",
              "type": "number",
              "label_code": "analysis.ctrl.confidence",
              "help_code": "analysis.help.confidence",
              "default": 95,
              "min": 50,
              "max": 99.9,
              "step": 0.1,
              "hint_code": "analysis.l1316_0",
              "glossary_codes": [
                "stats.confidence_level",
                "stats.confidence_interval"
              ]
            },
            {
              "id": "analysis-p-style",
              "key": "p_style",
              "type": "select",
              "label_code": "analysis.ctrl.p_style",
              "help_code": "analysis.help.p_style",
              "default": "gp",
              "options": [
                {
                  "value": "gp",
                  "label_code": "analysis.pstyle.gp",
                  "help_code": "analysis.help.p_gp"
                },
                {
                  "value": "apa",
                  "label_code": "analysis.pstyle.apa",
                  "help_code": "analysis.help.p_apa"
                },
                {
                  "value": "nejm",
                  "label_code": "analysis.pstyle.nejm",
                  "help_code": "analysis.help.p_nejm"
                }
              ],
              "glossary_codes": [
                "stats.p_value",
                "stats.significance_stars"
              ]
            },
            {
              "id": "analysis-p-digits",
              "key": "p_digits",
              "type": "number",
              "label_code": "analysis.ctrl.p_digits",
              "help_code": "analysis.help.p_digits",
              "default": 4,
              "min": 1,
              "max": 15,
              "step": 1
            }
          ]
        },
        {
          "id": "report",
          "label_code": "analysis.tab.report",
          "help_code": "analysis.help.tab.report",
          "controls": [
            {
              "id": "analysis-figure-type",
              "key": "figure_type",
              "type": "figure_picker",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.figure.none",
                  "help_code": "analysis.figure.none_help"
                },
                {
                  "value": "boxplot",
                  "label_code": "analysis.figure.boxplot",
                  "help_code": "analysis.figure.boxplot_help"
                },
                {
                  "value": "line_chart",
                  "label_code": "analysis.figure.line_chart",
                  "help_code": "analysis.figure.line_chart_help"
                }
              ],
              "glossary_codes": [
                "analysis.figure.boxplot",
                "analysis.figure.line_chart",
                "analysis.figure.method"
              ]
            },
            {
              "id": "analysis-figure-params",
              "key": "__figure_params__",
              "type": "figure_params",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": ""
            },
            {
              "id": "analysis-group-by",
              "key": "group_by",
              "type": "select",
              "label_code": "analysis.ctrl.group_by",
              "help_code": "analysis.help.group_by",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.opt.group_by_group",
                  "help_code": "analysis.help.group_by"
                },
                {
                  "value": "group,sample",
                  "label_code": "analysis.opt.group_by_sample",
                  "help_code": "analysis.help.group_by"
                }
              ]
            }
          ]
        }
      ],
      "glossary_codes": [
        "stats.roc_curve",
        "stats.auc",
        "stats.confidence_level",
        "stats.confidence_interval",
        "stats.p_value",
        "stats.significance_stars"
      ],
      "param_keys": [
        "alpha",
        "ci_method",
        "confidence",
        "figure",
        "figure_type",
        "group_by",
        "negative_group",
        "p_digits",
        "p_style",
        "positive_group",
        "report_results_as",
        "series",
        "timeout"
      ]
    },
    "bland_altman": {
      "tabs": [
        {
          "id": "design",
          "label_code": "analysis.tab.design",
          "help_code": "analysis.help.tab.design",
          "controls": [
            {
              "id": "analysis-method-a-series",
              "key": "method_a_series",
              "type": "select",
              "label_code": "analysis.ctrl.method_a_series",
              "help_code": "analysis.help.method_a_series",
              "default": "",
              "dynamic_options": "series",
              "glossary_codes": [
                "stats.bland_altman"
              ]
            },
            {
              "id": "analysis-method-b-series",
              "key": "method_b_series",
              "type": "select",
              "label_code": "analysis.ctrl.method_b_series",
              "help_code": "analysis.help.method_b_series",
              "default": "",
              "dynamic_options": "series",
              "glossary_codes": [
                "stats.bland_altman"
              ]
            },
            {
              "id": "analysis-diff-order",
              "key": "diff_order",
              "type": "select",
              "label_code": "analysis.ctrl.diff_order",
              "help_code": "analysis.help.diff_order",
              "default": "a_minus_b",
              "options_from": "analysis.opt.diff_order",
              "values": [
                "a_minus_b",
                "b_minus_a"
              ],
              "option_help": {
                "a_minus_b": "analysis.opt.diff_a_minus_b",
                "b_minus_a": "analysis.opt.diff_b_minus_a"
              },
              "glossary_codes": [
                "stats.bland_altman"
              ]
            },
            {
              "type": "static",
              "text_code": "analysis.notes.bland_altman_approx",
              "static_kind": "message"
            }
          ]
        },
        {
          "id": "options",
          "label_code": "analysis.tab.options",
          "help_code": "analysis.help.tab.options",
          "controls": [
            {
              "id": "analysis-confidence",
              "key": "confidence",
              "type": "number",
              "label_code": "analysis.ctrl.confidence",
              "help_code": "analysis.help.confidence",
              "default": 95,
              "min": 50,
              "max": 99.9,
              "step": 0.1,
              "hint_code": "analysis.l1316_0",
              "glossary_codes": [
                "stats.confidence_level",
                "stats.confidence_interval"
              ]
            },
            {
              "id": "analysis-p-style",
              "key": "p_style",
              "type": "select",
              "label_code": "analysis.ctrl.p_style",
              "help_code": "analysis.help.p_style",
              "default": "gp",
              "options": [
                {
                  "value": "gp",
                  "label_code": "analysis.pstyle.gp",
                  "help_code": "analysis.help.p_gp"
                },
                {
                  "value": "apa",
                  "label_code": "analysis.pstyle.apa",
                  "help_code": "analysis.help.p_apa"
                },
                {
                  "value": "nejm",
                  "label_code": "analysis.pstyle.nejm",
                  "help_code": "analysis.help.p_nejm"
                }
              ],
              "glossary_codes": [
                "stats.p_value",
                "stats.significance_stars"
              ]
            },
            {
              "id": "analysis-p-digits",
              "key": "p_digits",
              "type": "number",
              "label_code": "analysis.ctrl.p_digits",
              "help_code": "analysis.help.p_digits",
              "default": 4,
              "min": 1,
              "max": 15,
              "step": 1
            }
          ]
        },
        {
          "id": "report",
          "label_code": "analysis.tab.report",
          "help_code": "analysis.help.tab.report",
          "controls": [
            {
              "id": "analysis-figure-type",
              "key": "figure_type",
              "type": "figure_picker",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.figure.none",
                  "help_code": "analysis.figure.none_help"
                },
                {
                  "value": "boxplot",
                  "label_code": "analysis.figure.boxplot",
                  "help_code": "analysis.figure.boxplot_help"
                },
                {
                  "value": "line_chart",
                  "label_code": "analysis.figure.line_chart",
                  "help_code": "analysis.figure.line_chart_help"
                }
              ],
              "glossary_codes": [
                "analysis.figure.boxplot",
                "analysis.figure.line_chart",
                "analysis.figure.method"
              ]
            },
            {
              "id": "analysis-figure-params",
              "key": "__figure_params__",
              "type": "figure_params",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": ""
            },
            {
              "id": "analysis-group-by",
              "key": "group_by",
              "type": "select",
              "label_code": "analysis.ctrl.group_by",
              "help_code": "analysis.help.group_by",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.opt.group_by_group",
                  "help_code": "analysis.help.group_by"
                },
                {
                  "value": "group,sample",
                  "label_code": "analysis.opt.group_by_sample",
                  "help_code": "analysis.help.group_by"
                }
              ]
            }
          ]
        }
      ],
      "glossary_codes": [
        "stats.bland_altman",
        "stats.confidence_level",
        "stats.confidence_interval"
      ],
      "param_keys": [
        "alpha",
        "confidence",
        "diff_order",
        "figure",
        "figure_type",
        "group_by",
        "method_a_series",
        "method_b_series",
        "p_digits",
        "p_style",
        "series",
        "timeout"
      ]
    },
    "identify_outliers": {
      "tabs": [
        {
          "id": "design",
          "label_code": "analysis.tab.design",
          "help_code": "analysis.help.tab.design",
          "controls": [
            {
              "id": "analysis-outliers-method",
              "key": "test",
              "type": "select",
              "label_code": "analysis.ctrl.outlier_method",
              "help_code": "analysis.help.outlier_method",
              "default": "rout",
              "options_from": "analysis.test.identify_outliers",
              "values": [
                "rout",
                "grubbs",
                "grubbs_multiple"
              ],
              "option_help": {
                "rout": "stats.rout",
                "grubbs": "stats.grubbs",
                "grubbs_multiple": "stats.grubbs_multiple"
              },
              "glossary_codes": [
                "stats.rout",
                "stats.grubbs",
                "stats.outlier"
              ]
            },
            {
              "id": "analysis-outlier-q",
              "key": "q",
              "type": "number",
              "label_code": "analysis.ctrl.q",
              "help_code": "analysis.help.q",
              "default": 1.0,
              "min": 0.01,
              "max": 50,
              "step": 0.1,
              "glossary_codes": [
                "stats.rout"
              ]
            },
            {
              "id": "analysis-max-iterations",
              "key": "max_iterations",
              "type": "number",
              "label_code": "analysis.ctrl.max_iterations",
              "help_code": "analysis.help.max_iterations",
              "default": 10,
              "min": 1,
              "max": 100,
              "step": 1,
              "glossary_codes": [
                "stats.grubbs_multiple"
              ]
            },
            {
              "type": "static",
              "text_code": "analysis.notes.outliers_approx",
              "static_kind": "message"
            }
          ]
        },
        {
          "id": "options",
          "label_code": "analysis.tab.options",
          "help_code": "analysis.help.tab.options",
          "controls": [
            {
              "id": "analysis-confidence",
              "key": "confidence",
              "type": "number",
              "label_code": "analysis.ctrl.confidence",
              "help_code": "analysis.help.confidence",
              "default": 95,
              "min": 50,
              "max": 99.9,
              "step": 0.1,
              "hint_code": "analysis.l1316_0",
              "glossary_codes": [
                "stats.confidence_level",
                "stats.confidence_interval"
              ]
            },
            {
              "id": "analysis-p-style",
              "key": "p_style",
              "type": "select",
              "label_code": "analysis.ctrl.p_style",
              "help_code": "analysis.help.p_style",
              "default": "gp",
              "options": [
                {
                  "value": "gp",
                  "label_code": "analysis.pstyle.gp",
                  "help_code": "analysis.help.p_gp"
                },
                {
                  "value": "apa",
                  "label_code": "analysis.pstyle.apa",
                  "help_code": "analysis.help.p_apa"
                },
                {
                  "value": "nejm",
                  "label_code": "analysis.pstyle.nejm",
                  "help_code": "analysis.help.p_nejm"
                }
              ],
              "glossary_codes": [
                "stats.p_value",
                "stats.significance_stars"
              ]
            },
            {
              "id": "analysis-p-digits",
              "key": "p_digits",
              "type": "number",
              "label_code": "analysis.ctrl.p_digits",
              "help_code": "analysis.help.p_digits",
              "default": 4,
              "min": 1,
              "max": 15,
              "step": 1
            }
          ]
        },
        {
          "id": "report",
          "label_code": "analysis.tab.report",
          "help_code": "analysis.help.tab.report",
          "controls": [
            {
              "id": "analysis-figure-type",
              "key": "figure_type",
              "type": "figure_picker",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.figure.none",
                  "help_code": "analysis.figure.none_help"
                },
                {
                  "value": "boxplot",
                  "label_code": "analysis.figure.boxplot",
                  "help_code": "analysis.figure.boxplot_help"
                },
                {
                  "value": "line_chart",
                  "label_code": "analysis.figure.line_chart",
                  "help_code": "analysis.figure.line_chart_help"
                }
              ],
              "glossary_codes": [
                "analysis.figure.boxplot",
                "analysis.figure.line_chart",
                "analysis.figure.method"
              ]
            },
            {
              "id": "analysis-figure-params",
              "key": "__figure_params__",
              "type": "figure_params",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": ""
            },
            {
              "id": "analysis-group-by",
              "key": "group_by",
              "type": "select",
              "label_code": "analysis.ctrl.group_by",
              "help_code": "analysis.help.group_by",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.opt.group_by_group",
                  "help_code": "analysis.help.group_by"
                },
                {
                  "value": "group,sample",
                  "label_code": "analysis.opt.group_by_sample",
                  "help_code": "analysis.help.group_by"
                }
              ]
            }
          ]
        }
      ],
      "glossary_codes": [
        "stats.rout",
        "stats.grubbs",
        "stats.grubbs_multiple",
        "stats.outlier"
      ],
      "param_keys": [
        "alpha",
        "confidence",
        "figure",
        "figure_type",
        "group_by",
        "max_iterations",
        "p_digits",
        "p_style",
        "q",
        "series",
        "test",
        "timeout"
      ]
    },
    "simple_logistic_regression": {
      "tabs": [
        {
          "id": "design",
          "label_code": "analysis.tab.design",
          "help_code": "analysis.help.tab.design",
          "controls": [
            {
              "id": "analysis-logistic-roc",
              "key": "roc_curve",
              "type": "checkbox",
              "label_code": "analysis.ctrl.logistic_roc",
              "help_code": "analysis.help.logistic_roc",
              "default": true,
              "glossary_codes": [
                "stats.logistic_regression",
                "stats.auc"
              ]
            },
            {
              "type": "static",
              "text_code": "analysis.notes.logistic_approx",
              "static_kind": "message"
            }
          ]
        },
        {
          "id": "options",
          "label_code": "analysis.tab.options",
          "help_code": "analysis.help.tab.options",
          "controls": [
            {
              "id": "analysis-confidence",
              "key": "confidence",
              "type": "number",
              "label_code": "analysis.ctrl.confidence",
              "help_code": "analysis.help.confidence",
              "default": 95,
              "min": 50,
              "max": 99.9,
              "step": 0.1,
              "hint_code": "analysis.l1316_0",
              "glossary_codes": [
                "stats.confidence_level",
                "stats.confidence_interval"
              ]
            },
            {
              "id": "analysis-p-style",
              "key": "p_style",
              "type": "select",
              "label_code": "analysis.ctrl.p_style",
              "help_code": "analysis.help.p_style",
              "default": "gp",
              "options": [
                {
                  "value": "gp",
                  "label_code": "analysis.pstyle.gp",
                  "help_code": "analysis.help.p_gp"
                },
                {
                  "value": "apa",
                  "label_code": "analysis.pstyle.apa",
                  "help_code": "analysis.help.p_apa"
                },
                {
                  "value": "nejm",
                  "label_code": "analysis.pstyle.nejm",
                  "help_code": "analysis.help.p_nejm"
                }
              ],
              "glossary_codes": [
                "stats.p_value",
                "stats.significance_stars"
              ]
            },
            {
              "id": "analysis-p-digits",
              "key": "p_digits",
              "type": "number",
              "label_code": "analysis.ctrl.p_digits",
              "help_code": "analysis.help.p_digits",
              "default": 4,
              "min": 1,
              "max": 15,
              "step": 1
            }
          ]
        },
        {
          "id": "report",
          "label_code": "analysis.tab.report",
          "help_code": "analysis.help.tab.report",
          "controls": [
            {
              "id": "analysis-figure-type",
              "key": "figure_type",
              "type": "figure_picker",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.figure.none",
                  "help_code": "analysis.figure.none_help"
                },
                {
                  "value": "boxplot",
                  "label_code": "analysis.figure.boxplot",
                  "help_code": "analysis.figure.boxplot_help"
                },
                {
                  "value": "line_chart",
                  "label_code": "analysis.figure.line_chart",
                  "help_code": "analysis.figure.line_chart_help"
                }
              ],
              "glossary_codes": [
                "analysis.figure.boxplot",
                "analysis.figure.line_chart",
                "analysis.figure.method"
              ]
            },
            {
              "id": "analysis-figure-params",
              "key": "__figure_params__",
              "type": "figure_params",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": ""
            },
            {
              "id": "analysis-group-by",
              "key": "group_by",
              "type": "select",
              "label_code": "analysis.ctrl.group_by",
              "help_code": "analysis.help.group_by",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.opt.group_by_group",
                  "help_code": "analysis.help.group_by"
                },
                {
                  "value": "group,sample",
                  "label_code": "analysis.opt.group_by_sample",
                  "help_code": "analysis.help.group_by"
                }
              ]
            }
          ]
        }
      ],
      "glossary_codes": [
        "stats.logistic_regression",
        "stats.auc",
        "stats.confidence_interval",
        "stats.p_value",
        "stats.significance_stars"
      ],
      "param_keys": [
        "alpha",
        "confidence",
        "figure",
        "figure_type",
        "group_by",
        "p_digits",
        "p_style",
        "roc_curve",
        "series",
        "timeout"
      ]
    },
    "deming_regression": {
      "tabs": [
        {
          "id": "design",
          "label_code": "analysis.tab.design",
          "help_code": "analysis.help.tab.design",
          "controls": [
            {
              "id": "analysis-sd-type",
              "key": "sd_type",
              "type": "select",
              "label_code": "analysis.ctrl.sd_type",
              "help_code": "analysis.help.sd_type",
              "default": "equal_sd",
              "options_from": "analysis.opt.sd_type",
              "values": [
                "equal_sd",
                "ratio",
                "from_replicates"
              ],
              "option_help": {
                "equal_sd": "analysis.opt.sd_equal",
                "ratio": "analysis.opt.sd_ratio",
                "from_replicates": "analysis.opt.sd_replicates"
              },
              "glossary_codes": [
                "stats.deming"
              ]
            },
            {
              "id": "analysis-x-sd",
              "key": "x_sd",
              "type": "number",
              "label_code": "analysis.ctrl.x_sd",
              "help_code": "analysis.help.x_sd",
              "default": 1.0,
              "min": 0.0001,
              "max": 1000000,
              "step": 0.1,
              "glossary_codes": [
                "stats.deming"
              ]
            },
            {
              "id": "analysis-y-sd",
              "key": "y_sd",
              "type": "number",
              "label_code": "analysis.ctrl.y_sd",
              "help_code": "analysis.help.y_sd",
              "default": 1.0,
              "min": 0.0001,
              "max": 1000000,
              "step": 0.1,
              "glossary_codes": [
                "stats.deming"
              ]
            },
            {
              "id": "analysis-y-ci",
              "key": "y_ci",
              "type": "checkbox",
              "label_code": "analysis.ctrl.y_ci",
              "help_code": "analysis.help.y_ci",
              "default": false,
              "glossary_codes": [
                "stats.confidence_interval"
              ]
            },
            {
              "id": "analysis-y-ci-x",
              "key": "y_ci_x",
              "type": "number",
              "label_code": "analysis.ctrl.y_ci_x",
              "help_code": "analysis.help.y_ci_x",
              "default": 0.0,
              "step": 0.1,
              "glossary_codes": [
                "stats.deming"
              ]
            },
            {
              "type": "static",
              "text_code": "analysis.notes.deming_approx",
              "static_kind": "message"
            }
          ]
        },
        {
          "id": "options",
          "label_code": "analysis.tab.options",
          "help_code": "analysis.help.tab.options",
          "controls": [
            {
              "id": "analysis-confidence",
              "key": "confidence",
              "type": "number",
              "label_code": "analysis.ctrl.confidence",
              "help_code": "analysis.help.confidence",
              "default": 95,
              "min": 50,
              "max": 99.9,
              "step": 0.1,
              "hint_code": "analysis.l1316_0",
              "glossary_codes": [
                "stats.confidence_level",
                "stats.confidence_interval"
              ]
            },
            {
              "id": "analysis-p-style",
              "key": "p_style",
              "type": "select",
              "label_code": "analysis.ctrl.p_style",
              "help_code": "analysis.help.p_style",
              "default": "gp",
              "options": [
                {
                  "value": "gp",
                  "label_code": "analysis.pstyle.gp",
                  "help_code": "analysis.help.p_gp"
                },
                {
                  "value": "apa",
                  "label_code": "analysis.pstyle.apa",
                  "help_code": "analysis.help.p_apa"
                },
                {
                  "value": "nejm",
                  "label_code": "analysis.pstyle.nejm",
                  "help_code": "analysis.help.p_nejm"
                }
              ],
              "glossary_codes": [
                "stats.p_value",
                "stats.significance_stars"
              ]
            },
            {
              "id": "analysis-p-digits",
              "key": "p_digits",
              "type": "number",
              "label_code": "analysis.ctrl.p_digits",
              "help_code": "analysis.help.p_digits",
              "default": 4,
              "min": 1,
              "max": 15,
              "step": 1
            }
          ]
        },
        {
          "id": "report",
          "label_code": "analysis.tab.report",
          "help_code": "analysis.help.tab.report",
          "controls": [
            {
              "id": "analysis-figure-type",
              "key": "figure_type",
              "type": "figure_picker",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.figure.none",
                  "help_code": "analysis.figure.none_help"
                },
                {
                  "value": "boxplot",
                  "label_code": "analysis.figure.boxplot",
                  "help_code": "analysis.figure.boxplot_help"
                },
                {
                  "value": "line_chart",
                  "label_code": "analysis.figure.line_chart",
                  "help_code": "analysis.figure.line_chart_help"
                }
              ],
              "glossary_codes": [
                "analysis.figure.boxplot",
                "analysis.figure.line_chart",
                "analysis.figure.method"
              ]
            },
            {
              "id": "analysis-figure-params",
              "key": "__figure_params__",
              "type": "figure_params",
              "label_code": "analysis.figure.label",
              "help_code": "analysis.figure.hint",
              "default": ""
            },
            {
              "id": "analysis-group-by",
              "key": "group_by",
              "type": "select",
              "label_code": "analysis.ctrl.group_by",
              "help_code": "analysis.help.group_by",
              "default": "",
              "options": [
                {
                  "value": "",
                  "label_code": "analysis.opt.group_by_group",
                  "help_code": "analysis.help.group_by"
                },
                {
                  "value": "group,sample",
                  "label_code": "analysis.opt.group_by_sample",
                  "help_code": "analysis.help.group_by"
                }
              ]
            }
          ]
        }
      ],
      "glossary_codes": [
        "stats.deming",
        "stats.confidence_level",
        "stats.confidence_interval",
        "stats.p_value"
      ],
      "param_keys": [
        "alpha",
        "confidence",
        "figure",
        "figure_type",
        "group_by",
        "p_digits",
        "p_style",
        "series",
        "sd_type",
        "timeout",
        "x_sd",
        "y_ci",
        "y_ci_x",
        "y_sd"
      ]
    }
  },
  "strict_param_keys": [
    "p_style",
    "p_digits",
    "distribution",
    "mc_approach",
    "mc_fdr_method",
    "mc_alpha",
    "mc_fdr_q",
    "alternative",
    "difference_order",
    "pop_mean",
    "rm_method",
    "rm_variance",
    "rm_df",
    "sphericity_correction",
    "rm_post_hoc_adjust",
    "graph_specs",
    "format_graph",
    "format_axes",
    "format_pairwise",
    "format_cld",
    "cld_sort",
    "auto_graphs"
  ]
};
