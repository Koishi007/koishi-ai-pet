"""Minecraft 面板样式：选择器留在本模块，取值走 `pet.theme`。"""

from pet import theme

# 34px 关闭钮的胶囊半径，取高度一半
CLOSE_RADIUS = 17
BUTTON_RADIUS = 9

PANEL_QSS = f"""
QWidget#playtogetherBg {{
    background: {theme.SURFACE};
    border: {theme.BORDER}px solid {theme.INK};
    border-radius: {theme.RADIUS_XL}px;
}}
"""

BASE_QSS = f"""
QWidget {{
    color: {theme.INK};
}}
QLabel {{
    color: {theme.INK};
    background: transparent;
}}
QLabel#sectionTitle {{
    font-size: 11px;
    font-weight: 800;
    color: {theme.INK_SOFT};
}}
QLabel#hint {{
    font-size: 11px;
    color: {theme.INK_MUTED};
}}
"""

CLOSE_QSS = f"""
QPushButton {{
    background: {theme.SURFACE};
    border: {theme.BORDER}px solid {theme.INK};
    border-radius: {CLOSE_RADIUS}px;
    padding: 0px;
    font-size: 15px;
    color: {theme.INK};
}}
QPushButton:hover {{
    background: {theme.DANGER};
    color: {theme.SURFACE};
    border-color: {theme.INK};
}}
"""

FIELD_QSS = f"""
QLineEdit, QSpinBox {{
    background: {theme.SURFACE};
    border: {theme.BORDER}px solid {theme.INK};
    border-radius: {BUTTON_RADIUS}px;
    padding: 3px 6px;
    font-size: 12px;
    color: {theme.INK};
}}
QLineEdit:disabled, QSpinBox:disabled {{
    color: {theme.INK_MUTED};
    border-color: {theme.INK_MUTED};
}}
QCheckBox {{
    font-size: 12px;
    color: {theme.INK};
}}
"""

BUTTON_QSS = f"""
QPushButton {{
    background: {theme.SURFACE};
    border: {theme.BORDER}px solid {theme.INK};
    border-radius: {BUTTON_RADIUS}px;
    padding: 5px 12px;
    font-size: 12px;
    color: {theme.INK};
}}
QPushButton:hover {{
    background: {theme.PRIMARY_SOFT};
}}
QPushButton:disabled {{
    color: {theme.INK_MUTED};
    border-color: {theme.INK_MUTED};
}}
"""

PRIMARY_BUTTON_QSS = BUTTON_QSS + f"""
QPushButton {{
    background: {theme.PRIMARY};
    color: {theme.SURFACE};
}}
QPushButton:hover {{
    background: {theme.PRIMARY_HOVER};
}}
QPushButton:disabled {{
    background: {theme.INK_MUTED};
    color: {theme.SURFACE};
}}
"""

# 14px 问号方框的圆角，取边长一半
HELP_RADIUS = 7

HELP_QSS = f"""
QLabel {{
    color: {theme.INK_SOFT};
    border: 1.5px solid {theme.INK};
    border-radius: {HELP_RADIUS}px;
    font-size: 10px;
    background: {theme.SURFACE};
}}
"""

CHIP_QSS = f"""
QLabel#statusChip {{
    background: {theme.PRIMARY_SOFT};
    border: {theme.BORDER}px solid {theme.INK};
    border-radius: {theme.RADIUS_SM}px;
    padding: 1px 8px;
    font-size: 11px;
    font-weight: 700;
    color: {theme.PRIMARY_DEEP};
}}
"""

# 右侧活动记录：等宽字体便于对齐时间戳，浅底与左列表单区分开
ACTIVITY_QSS = f"""
QPlainTextEdit#activityView {{
    background: {theme.SURFACE};
    border: {theme.BORDER}px solid {theme.INK_SOFT};
    border-radius: {theme.RADIUS_SM}px;
    color: {theme.INK};
    font-family: "Consolas", "Courier New", monospace;
    font-size: 11px;
    padding: 4px;
}}
"""
