# -*- coding: utf-8 -*-
"""主题系统：玻璃半透明配色 token，QSS 由模板生成。

设计规范（本轮改版）：
- 双层背景：窗口根节点用极轻的纵向渐变打底，侧栏用 rgba 半透明玻璃面板叠在上面
- 半透明只出现在"面板 / 胶囊 / 卡片"这类容器上，文字始终高对比
- 圆角阶梯：窗口 14 / 卡片 14 / 行 12 / 胶囊 999
- 字号整体上调 1~4px，标题层级用 21 / 17 / 15 / 13.5 四档
- 无重阴影、无模糊特效（性能优先），层次由 1px 描边 + 微透底色实现
"""

THEMES = {
    "暗色": {
        "BG": "#0f0f0f", "SURFACE": "#1c1c1e", "SURFACE2": "#26262a",
        "BORDER": "#313136", "TEXT": "#f2f2f4", "TEXT2": "#a6a6ad",
        "GRID_TEXT": "#e8e8ea", "NAV_TEXT": "#dcdce2", "ACCENT": "#ff4e45", "ACCENT2": "#e63c34",
        "ACCENT_TEXT": "#ffffff",
        "ROOT_TOP": "#18191c", "ROOT_BOTTOM": "#0b0c0e",
        "SIDEBAR_BG": "rgba(255,255,255,0.062)",
        "SIDEBAR_LINE": "rgba(255,255,255,0.09)",
        "GLASS_HI": "rgba(255,255,255,0.05)",
        "GLOW": "rgba(255,78,69,0.075)",
        "HOVER": "rgba(255,255,255,0.08)",
        "ROW_HOVER": "rgba(255,255,255,0.075)",
        "ROW_ACTIVE": "rgba(255,255,255,0.10)",
        "NAV_SEL": "rgba(255,255,255,0.095)",
        "PILL_BG": "rgba(255,255,255,0.07)",
        "PILL_BORDER": "rgba(255,255,255,0.10)",
        "BADGE_BG": "rgba(255,255,255,0.07)",
        "CHIP_BG": "rgba(255,255,255,0.06)",
        "CHIP_HOVER": "rgba(255,255,255,0.12)",
        "CHIP_SEL_BG": "#f1f1f1", "CHIP_SEL_TEXT": "#0f0f0f",
        "SEL_BG": "rgba(255,78,69,0.16)", "SEL_BORDER": "rgba(255,78,69,0.55)",
        "MENU_BG": "#242427",
    },
    "亮色": {
        "BG": "#f6f7f9", "SURFACE": "#ffffff", "SURFACE2": "#eef0f4",
        "BORDER": "#e1e5eb", "TEXT": "#14161a", "TEXT2": "#5d6470",
        "GRID_TEXT": "#22262d", "NAV_TEXT": "#2a2f38", "ACCENT": "#e62117", "ACCENT2": "#cc1d14",
        "ACCENT_TEXT": "#ffffff",
        "ROOT_TOP": "#fbfcfe", "ROOT_BOTTOM": "#eceff4",
        "SIDEBAR_BG": "rgba(255,255,255,0.72)",
        "SIDEBAR_LINE": "rgba(15,20,30,0.06)",
        "GLASS_HI": "rgba(255,255,255,0.75)",
        "GLOW": "rgba(230,33,23,0.016)",
        "HOVER": "rgba(20,25,35,0.06)",
        "ROW_HOVER": "rgba(20,25,35,0.055)",
        "ROW_ACTIVE": "rgba(20,25,35,0.05)",
        "NAV_SEL": "#eceef3",
        "PILL_BG": "rgba(255,255,255,0.85)",
        "PILL_BORDER": "rgba(15,20,30,0.08)",
        "BADGE_BG": "rgba(20,25,35,0.055)",
        "CHIP_BG": "rgba(255,255,255,0.82)",
        "CHIP_HOVER": "rgba(20,25,35,0.05)",
        "CHIP_SEL_BG": "#0f0f0f", "CHIP_SEL_TEXT": "#ffffff",
        "SEL_BG": "rgba(230,33,23,0.10)", "SEL_BORDER": "rgba(230,33,23,0.45)",
        "MENU_BG": "#ffffff",
    },
    "柔白": {
        # 白色但不刺眼：底色是带一点灰绿的纸白，卡片只比底色亮一级，
        # 正文用墨灰而不是纯黑，强调色也压低了饱和度——长时间看不累。
        "BG": "#e8eae5", "SURFACE": "#f5f6f2", "SURFACE2": "#dfe2db",
        "BORDER": "#d3d6cf", "TEXT": "#242823", "TEXT2": "#61675e",
        "GRID_TEXT": "#2c302b", "NAV_TEXT": "#343932", "ACCENT": "#c0463a", "ACCENT2": "#a93a2f",
        "ACCENT_TEXT": "#ffffff",
        "ROOT_TOP": "#eff1ec", "ROOT_BOTTOM": "#dcdfd8",
        "SIDEBAR_BG": "rgba(255,255,255,0.58)",
        "SIDEBAR_LINE": "rgba(28,36,28,0.075)",
        "GLASS_HI": "rgba(255,255,255,0.62)",
        "GLOW": "rgba(192,70,58,0.018)",
        "HOVER": "rgba(28,36,28,0.055)",
        "ROW_HOVER": "rgba(28,36,28,0.05)",
        "ROW_ACTIVE": "rgba(28,36,28,0.045)",
        "NAV_SEL": "#dee1da",
        "PILL_BG": "rgba(255,255,255,0.72)",
        "PILL_BORDER": "rgba(28,36,28,0.09)",
        "BADGE_BG": "rgba(28,36,28,0.05)",
        "CHIP_BG": "rgba(255,255,255,0.72)",
        "CHIP_HOVER": "rgba(28,36,28,0.05)",
        "CHIP_SEL_BG": "#2a3029", "CHIP_SEL_TEXT": "#f3f5f0",
        "SEL_BG": "rgba(192,70,58,0.10)", "SEL_BORDER": "rgba(192,70,58,0.42)",
        "MENU_BG": "#f5f6f2",
    },
    "奶白色": {
        "BG": "#f8f3ea", "SURFACE": "#fffdf7", "SURFACE2": "#f1eadc",
        "BORDER": "#e6ddca", "TEXT": "#3a3327", "TEXT2": "#716656",
        "GRID_TEXT": "#4a4234", "NAV_TEXT": "#4c4435", "ACCENT": "#c65c2e", "ACCENT2": "#b55127",
        "ACCENT_TEXT": "#ffffff",
        "ROOT_TOP": "#fbf7ee", "ROOT_BOTTOM": "#efe8d8",
        "SIDEBAR_BG": "rgba(255,251,240,0.72)",
        "SIDEBAR_LINE": "rgba(90,70,40,0.07)",
        "GLASS_HI": "rgba(255,251,240,0.75)",
        "GLOW": "rgba(198,92,46,0.022)",
        "HOVER": "rgba(90,70,40,0.06)",
        "ROW_HOVER": "rgba(90,70,40,0.055)",
        "ROW_ACTIVE": "rgba(90,70,40,0.05)",
        "NAV_SEL": "#efe8d9",
        "PILL_BG": "rgba(255,252,244,0.85)",
        "PILL_BORDER": "rgba(90,70,40,0.09)",
        "BADGE_BG": "rgba(90,70,40,0.055)",
        "CHIP_BG": "rgba(255,252,244,0.82)",
        "CHIP_HOVER": "rgba(90,70,40,0.05)",
        "CHIP_SEL_BG": "#3a3327", "CHIP_SEL_TEXT": "#fff8ea",
        "SEL_BG": "rgba(198,92,46,0.11)", "SEL_BORDER": "rgba(198,92,46,0.45)",
        "MENU_BG": "#fffdf7",
    },
    "暖米": {
        "BG": "#171310", "SURFACE": "#221d18", "SURFACE2": "#2b2620",
        "BORDER": "#3a3228", "TEXT": "#f0e8dc", "TEXT2": "#a89b8b",
        "GRID_TEXT": "#dcd2c3", "NAV_TEXT": "#e2d5c4", "ACCENT": "#ff6b4a", "ACCENT2": "#e2542f",
        "ACCENT_TEXT": "#1c0e06",
        "ROOT_TOP": "#1e1915", "ROOT_BOTTOM": "#100d0a",
        "SIDEBAR_BG": "rgba(255,235,210,0.05)",
        "SIDEBAR_LINE": "rgba(255,235,210,0.08)",
        "GLASS_HI": "rgba(255,235,210,0.05)",
        "GLOW": "rgba(255,107,74,0.065)",
        "HOVER": "rgba(255,236,214,0.07)",
        "ROW_HOVER": "rgba(255,236,214,0.065)",
        "ROW_ACTIVE": "rgba(255,236,214,0.06)",
        "NAV_SEL": "rgba(255,240,220,0.09)",
        "PILL_BG": "rgba(255,236,214,0.06)",
        "PILL_BORDER": "rgba(255,236,214,0.10)",
        "BADGE_BG": "rgba(255,236,214,0.07)",
        "CHIP_BG": "rgba(255,236,214,0.055)",
        "CHIP_HOVER": "rgba(255,236,214,0.11)",
        "CHIP_SEL_BG": "#f0e8dc", "CHIP_SEL_TEXT": "#171310",
        "SEL_BG": "rgba(255,107,74,0.16)", "SEL_BORDER": "rgba(255,107,74,0.5)",
        "MENU_BG": "#292420",
    },
    "墨绿": {
        "BG": "#0c1210", "SURFACE": "#16201c", "SURFACE2": "#1c2925",
        "BORDER": "#263530", "TEXT": "#e4efe9", "TEXT2": "#8ba79b",
        "GRID_TEXT": "#c7d8d0", "NAV_TEXT": "#cfe0d6", "ACCENT": "#2ecc8f", "ACCENT2": "#27b57e",
        "ACCENT_TEXT": "#06231a",
        "ROOT_TOP": "#131f1a", "ROOT_BOTTOM": "#080e0b",
        "SIDEBAR_BG": "rgba(220,255,240,0.045)",
        "SIDEBAR_LINE": "rgba(220,255,240,0.07)",
        "GLASS_HI": "rgba(220,255,240,0.045)",
        "GLOW": "rgba(46,204,143,0.06)",
        "HOVER": "rgba(255,255,255,0.06)",
        "ROW_HOVER": "rgba(220,255,240,0.06)",
        "ROW_ACTIVE": "rgba(220,255,240,0.06)",
        "NAV_SEL": "rgba(220,255,240,0.09)",
        "PILL_BG": "rgba(220,255,240,0.05)",
        "PILL_BORDER": "rgba(220,255,240,0.09)",
        "BADGE_BG": "rgba(220,255,240,0.06)",
        "CHIP_BG": "rgba(220,255,240,0.05)",
        "CHIP_HOVER": "rgba(220,255,240,0.10)",
        "CHIP_SEL_BG": "#e4efe9", "CHIP_SEL_TEXT": "#0c1210",
        "SEL_BG": "rgba(46,204,143,0.16)", "SEL_BORDER": "rgba(46,204,143,0.5)",
        "MENU_BG": "#1d2a25",
    },
}

QSS_TEMPLATE = """
* {{ font-family: {FONT}; }}

#root {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                stop:0 {ROOT_TOP}, stop:1 {ROOT_BOTTOM});
    border: 1px solid {BORDER}; border-radius: 14px;
}}
#root[winMax="true"] {{ border-radius: 0; border: none; }}

#dlgRoot {{
    background: {BG}; border: 1px solid {BORDER}; border-radius: 14px;
}}

/* ---- 玻璃侧栏：底色由 GlassSidebar 自绘，这里只留占位 ---- */
#sidebar {{ background: transparent; border: none; }}
#navScroll, #navScroll > QWidget > QWidget {{ background: transparent; border: none; }}
#navBody {{ background: transparent; }}

#titlebar {{ background: transparent; border: none; }}
#appTitle {{ color: {TEXT}; font-size: 18px; font-weight: 700; }}
#sectionTitle {{ color: {TEXT}; font-size: 21px; font-weight: 600; }}
#sideFootLabel {{ color: {TEXT2}; font-size: 13px; background: transparent; }}

/* ---- 顶栏图标按钮（尺寸/背景由 AnimatedIconButton 自绘） ---- */
#titleBtn {{ background: transparent; border: none; padding: 0; }}
#titleBtn[isClose="true"] {{ background: transparent; }}

/* ---- 胶囊搜索框 ---- */
#searchPill {{
    background: {PILL_BG}; border: 1px solid {PILL_BORDER};
    border-radius: 21px;
}}
#searchPill[focused="true"] {{
    background: {SURFACE2}; border: 1px solid {SEL_BORDER};
}}
QLineEdit#searchBox {{
    background: transparent; color: {TEXT}; border: none;
    padding: 0 2px; font-size: 14px;
    selection-background-color: {ACCENT}; selection-color: {ACCENT_TEXT};
}}

/* ---- 图标卡片网格（卡片外观由 GridDelegate 自绘） ---- */
QListWidget#appGrid {{
    background: transparent; border: none; outline: 0;
    font-size: 14px; color: {TEXT2};
}}
QListWidget#appGrid::item {{
    color: {GRID_TEXT}; border: none; background: transparent;
}}
QLabel#emptyState {{
    color: {TEXT2}; font-size: 13.5px; background: transparent;
}}
QWidget#emptyState {{
    background: transparent;
}}
QLabel#emptyTitle {{
    color: {TEXT}; font-size: 17px; font-weight: 600; background: transparent;
}}
QListWidget#appGrid::item:hover {{ background: transparent; }}
QListWidget#appGrid::item:selected {{ background: transparent; }}

/* ---- 通用按钮 ---- */
QPushButton {{
    background: transparent; color: {GRID_TEXT};
    border: 1px solid {BORDER}; border-radius: 12px;
    padding: 7px 16px; font-size: 13px;
}}
QPushButton:hover {{ background: {HOVER}; color: {TEXT}; }}
QPushButton:pressed {{ background: {SURFACE2}; }}

QPushButton#btnPrimary {{
    background: {ACCENT}; color: {ACCENT_TEXT};
    border: none; font-weight: 600;
}}
QPushButton#btnPrimary:hover {{ background: {ACCENT2}; }}
QPushButton#btnPrimary:pressed {{ background: {ACCENT}; }}

/* ---- 「+ 新建分类」小圆角按钮（设置 → 分类规则） ---- */
QPushButton#btnCreate {{
    background: {SURFACE2}; color: {TEXT};
    border: 1px solid {BORDER}; border-radius: 10px;
    padding: 0 16px 0 12px; font-size: 13px; font-weight: 600;
}}
QPushButton#btnCreate:hover {{
    background: {HOVER}; border-color: {TEXT2}; color: {TEXT};
}}
QPushButton#btnCreate:pressed {{ background: {SEL_BG}; }}

/* ---- 右键菜单 / 托盘菜单 ---- */
QMenu {{
    background: {MENU_BG}; border: 1px solid {BORDER}; border-radius: 12px;
    padding: 6px; color: {GRID_TEXT}; font-size: 13.5px;
}}
QMenu::item {{ padding: 10px 24px 10px 12px; border-radius: 9px; margin: 3px 4px; }}
QMenu::item:selected {{ background: {ROW_HOVER}; color: {TEXT}; }}
QMenu::item:disabled {{ color: {TEXT2}; }}
QMenu::separator {{ height: 1px; background: {BORDER}; margin: 7px 10px; }}
QMenu::indicator {{ width: 14px; height: 14px; }}

QToolTip {{
    background: {SURFACE2}; color: {TEXT}; border: 1px solid {BORDER};
    border-radius: 8px; padding: 5px 9px; font-size: 12.5px;
}}

/* ---- 底部轻提示 Toast（底色由组件自绘） ---- */
QLabel#toast {{
    color: {TEXT}; font-size: 13px; background: transparent;
    padding: 9px 20px;
}}

/* ---- 语音聆听反馈条 ---- */
QLabel#voiceHint {{
    color: {TEXT2}; font-size: 12.5px; background: transparent;
}}

/* ---- 规则对话框 ---- */
QTableWidget {{
    background: {SURFACE}; color: {GRID_TEXT}; gridline-color: {BORDER};
    border: 1px solid {BORDER}; border-radius: 12px; font-size: 13px;
}}
QHeaderView::section {{
    background: {SURFACE2}; color: {TEXT2}; border: none; padding: 8px;
    font-size: 12.5px;
}}
QComboBox {{
    background: {SURFACE2}; color: {GRID_TEXT}; border: 1px solid transparent;
    border-radius: 10px; padding: 5px 12px; font-size: 13px;
}}
QComboBox QAbstractItemView {{
    background: {MENU_BG}; color: {GRID_TEXT}; border: 1px solid {BORDER};
    selection-background-color: {ROW_HOVER}; selection-color: {TEXT};
    font-size: 13px;
}}
/* 自绘箭头的下拉框（FlatCombo）：屏蔽原生箭头子控件 */
QComboBox#setCombo {{
    padding: 0 34px 0 12px;
    border: 1px solid {BORDER}; border-radius: 10px;
}}
QComboBox#setCombo::drop-down {{
    border: none; background: transparent; width: 0;
}}
QComboBox#setCombo::down-arrow {{ image: none; width: 0; height: 0; }}

/* ---- 设置对话框（二级菜单 + 设置卡片） ---- */
#setRoot {{
    background: {BG}; border: 1px solid {BORDER}; border-radius: 14px;
}}
#setNav {{
    background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 12px;
}}
#setNavTitle {{ color: {TEXT2}; font-size: 12px; background: transparent; }}
#setPageTitle {{ color: {TEXT}; font-size: 19px; font-weight: 600; }}
#setPageHint {{ color: {TEXT2}; font-size: 13px; }}
#setCard {{
    background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 12px;
}}
#setRowTitle {{ color: {TEXT}; font-size: 14px; font-weight: 600; }}
#setRowHint {{ color: {TEXT2}; font-size: 12.5px; }}
#setValue {{ color: {TEXT}; font-size: 13px; font-weight: 600; }}
#setStatus {{ color: {TEXT2}; font-size: 12.5px; }}
#setStatusOn {{ color: {ACCENT}; font-size: 12.5px; font-weight: 600; }}
QSlider::groove:horizontal {{
    height: 4px; background: {BORDER}; border-radius: 2px;
}}
QSlider::sub-page:horizontal {{
    background: {ACCENT}; border-radius: 2px;
}}
QSlider::handle:horizontal {{
    background: {TEXT}; width: 15px; height: 15px;
    margin: -6px 0; border-radius: 7px;
}}
QSlider::handle:horizontal:hover {{ background: {ACCENT}; }}

/* ---- 设置页输入框 / 规则行 ---- */
QLineEdit#setInput {{
    background: {SURFACE2}; color: {TEXT}; border: 1px solid {BORDER};
    border-radius: 10px; padding: 0 12px; font-size: 13.5px;
    selection-background-color: {ACCENT}; selection-color: {ACCENT_TEXT};
}}
QLineEdit#setInput:focus {{ border: 1px solid {SEL_BORDER}; }}
QLineEdit#setInput:disabled {{ color: {TEXT2}; }}
#rulesScroll, #rulesScroll > QWidget > QWidget {{ background: transparent; }}
#ruleRow {{
    background: {SURFACE2}; border: 1px solid {BORDER}; border-radius: 9px;
}}
#ruleKw {{ color: {TEXT}; font-size: 13.5px; background: transparent; }}
#ruleCat {{ color: {TEXT2}; font-size: 12.5px; background: transparent; }}
QToolButton#ruleDel {{
    background: transparent; border: none; border-radius: 7px;
}}
QToolButton#ruleDel:hover {{ background: {HOVER}; }}

/* ---- 滚动条 ---- */
QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px; }}
QScrollBar::handle:vertical {{
    background: {BORDER}; border-radius: 3px; min-height: 32px;
}}
QScrollBar::handle:vertical:hover {{ background: {TEXT2}; }}
QScrollBar::add-line, QScrollBar::sub-line,
QScrollBar::add-page, QScrollBar::sub-page {{
    height: 0; width: 0; background: transparent;
}}
QScrollBar:horizontal {{ background: transparent; height: 6px; }}
QScrollBar::handle:horizontal {{ background: {BORDER}; border-radius: 3px; }}

QMessageBox {{ background: {BG}; }}
QMessageBox QLabel {{ color: {TEXT}; font-size: 13.5px; }}

QLabel#dlgTip {{
    color: {TEXT2}; font-size: 13px; background: {SURFACE2};
    border-radius: 12px; padding: 11px 13px;
}}
QLabel#dlgTitle {{
    color: {TEXT}; font-size: 16px; font-weight: 600; background: transparent;
}}

/* ---- 桌面体检 ---- */
#healthScroll, #healthScroll > QWidget > QWidget {{
    background: transparent;
}}
#healthRow {{
    background: {SURFACE2}; border: 1px solid {BORDER}; border-radius: 10px;
}}
#healthRow:hover {{ background: {HOVER}; }}
#healthName {{ color: {TEXT}; font-size: 13.5px; background: transparent; }}
#healthHint {{ color: {TEXT2}; font-size: 12px; background: transparent; }}
#healthSummary {{ color: {TEXT2}; font-size: 13px; background: transparent; }}
#healthEmpty {{ color: {TEXT2}; font-size: 14px; background: transparent; }}
"""


# 界面字体栈：Roboto（西文/数字）+ 微软雅黑（中文）+ sans-serif 兜底
FONT_STACK = ('"Roboto", "Microsoft YaHei UI", "Microsoft YaHei", '
              'sans-serif')


def build_qss(theme_name, font_stack=None):
    t = THEMES.get(theme_name, THEMES["暗色"])
    t = dict(t, FONT=font_stack or FONT_STACK)
    return QSS_TEMPLATE.format(**t)


def theme_tokens(theme_name):
    return THEMES.get(theme_name, THEMES["暗色"])
