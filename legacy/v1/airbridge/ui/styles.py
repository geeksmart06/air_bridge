"""Modern Fluid Dark Theme Stylesheet for Air Bridge (PyQt6)."""

DARK_THEME_QSS = """
/* Global Window & Font */
QMainWindow, QDialog {
    background-color: #121214;
    color: #E2E8F0;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
    font-size: 14px;
}

/* Central Widget & Splitters */
QWidget {
    color: #E2E8F0;
}

QSplitter::handle {
    background-color: #27272A;
    width: 1px;
}

/* Left Sidebar */
#SidebarWidget {
    background-color: #18181B;
    border-right: 1px solid #27272A;
}

#UserProfileCard {
    background-color: #202024;
    border-radius: 10px;
    padding: 10px;
    border: 1px solid #2D2D32;
}

#AvatarLabel {
    background-color: #6C5CE7;
    color: #FFFFFF;
    font-weight: bold;
    font-size: 16px;
    border-radius: 20px;
    min-width: 40px;
    max-width: 40px;
    min-height: 40px;
    max-height: 40px;
}

#SearchBox {
    background-color: #27272A;
    border: 1px solid #3F3F46;
    border-radius: 8px;
    padding: 8px 12px;
    color: #F4F4F5;
}

#SearchBox:focus {
    border: 1px solid #6C5CE7;
}

/* Peer List */
QListWidget {
    background-color: transparent;
    border: none;
    outline: none;
}

QListWidget::item {
    background-color: #202024;
    border-radius: 10px;
    padding: 10px;
    margin-bottom: 6px;
    border: 1px solid #2D2D32;
}

QListWidget::item:hover {
    background-color: #27272A;
    border: 1px solid #3F3F46;
}

QListWidget::item:selected {
    background-color: #2D264B;
    border: 1px solid #6C5CE7;
}

/* Chat Main Area */
#ChatMainWidget {
    background-color: #121214;
}

#ChatHeader {
    background-color: #18181B;
    border-bottom: 1px solid #27272A;
    padding: 12px 20px;
}

#HeaderTitle {
    font-size: 16px;
    font-weight: bold;
    color: #F4F4F5;
}

#HeaderSub {
    font-size: 12px;
    color: #A1A1AA;
}

#E2EBadge {
    background-color: #10B981;
    color: #064E3B;
    font-size: 11px;
    font-weight: bold;
    padding: 4px 10px;
    border-radius: 12px;
}

/* Scroll Area & Messages */
QScrollArea {
    border: none;
    background-color: transparent;
}

#MessageContainer {
    background-color: transparent;
}

/* Message Bubbles */
.OutgoingBubble {
    background-color: #6C5CE7;
    color: #FFFFFF;
    border-radius: 16px;
    border-bottom-right-radius: 4px;
    padding: 10px 14px;
    max-width: 450px;
}

.IncomingBubble {
    background-color: #27272A;
    color: #F4F4F5;
    border-radius: 16px;
    border-bottom-left-radius: 4px;
    padding: 10px 14px;
    max-width: 450px;
}

.MessageMeta {
    font-size: 11px;
    color: #A1A1AA;
    margin-top: 2px;
}

.RelayBadge {
    font-size: 10px;
    color: #F59E0B;
    background-color: #78350F;
    padding: 2px 6px;
    border-radius: 4px;
}

/* Input Area */
#InputContainer {
    background-color: #18181B;
    border-top: 1px solid #27272A;
    padding: 12px 20px;
}

#MessageInput {
    background-color: #27272A;
    border: 1px solid #3F3F46;
    border-radius: 20px;
    padding: 10px 16px;
    color: #F4F4F5;
    font-size: 14px;
}

#MessageInput:focus {
    border: 1px solid #6C5CE7;
}

QPushButton#SendButton {
    background-color: #6C5CE7;
    color: #FFFFFF;
    border: none;
    border-radius: 20px;
    font-weight: bold;
    padding: 10px 20px;
    min-width: 70px;
}

QPushButton#SendButton:hover {
    background-color: #5B4DCC;
}

QPushButton#SendButton:disabled {
    background-color: #3F3F46;
    color: #71717A;
}

/* Setup Dialog */
#SetupContainer {
    background-color: #18181B;
    border-radius: 12px;
    padding: 30px;
}

#TitleLabel {
    font-size: 22px;
    font-weight: bold;
    color: #F4F4F5;
}

QLineEdit {
    background-color: #27272A;
    border: 1px solid #3F3F46;
    border-radius: 8px;
    padding: 10px;
    color: #FFFFFF;
}

QLineEdit:focus {
    border: 1px solid #6C5CE7;
}

QPushButton#PrimaryButton {
    background-color: #6C5CE7;
    color: #FFFFFF;
    border: none;
    border-radius: 8px;
    font-weight: bold;
    padding: 12px;
    font-size: 14px;
}

QPushButton#PrimaryButton:hover {
    background-color: #5B4DCC;
}
"""
