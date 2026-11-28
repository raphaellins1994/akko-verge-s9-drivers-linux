"""Custom CSS styling for Akko Verge S9 Studio (Akko Purple accent)."""

APP_CSS = """
@define-color accent_bg_color #7C4DFF;
@define-color accent_color #9C75FF;

.akko-hero-card {
    background: linear-gradient(135deg, alpha(#673AB7, 0.24), alpha(#1E1833, 0.45));
    border: 1px solid alpha(#8E6BFF, 0.32);
    border-radius: 16px;
    padding: 18px;
}

.akko-sidebar-header {
    background: alpha(#673AB7, 0.14);
    border: 1px solid alpha(#8E6BFF, 0.25);
    border-radius: 12px;
    padding: 12px;
    margin: 8px;
}

.akko-preset-pill {
    border-radius: 10px;
    padding: 8px 14px;
    font-weight: 600;
}

.akko-preset-pill.active-preset {
    background: #673AB7;
    color: #FFFFFF;
}

.akko-voice-card {
    border-radius: 12px;
    padding: 10px 14px;
    min-width: 108px;
}

.akko-voice-card.active-preset {
    background: #673AB7;
    color: #FFFFFF;
}

.akko-status-ok {
    color: #4CAF50;
    font-weight: 700;
}

.akko-status-warn {
    color: #FF9800;
    font-weight: 700;
}

.akko-status-err {
    color: #F44336;
    font-weight: 700;
}

.akko-filter-card {
    background: alpha(@card_bg_color, 0.85);
    border: 1px solid alpha(@borders, 0.6);
    border-radius: 12px;
    padding: 12px;
}

.akko-udev-banner {
    background: alpha(#FF9800, 0.14);
    border: 1px solid alpha(#FF9800, 0.45);
    border-radius: 12px;
    padding: 14px;
}

.akko-mono {
    font-family: monospace;
}

levelbar.akko-battery block.filled {
    background-color: #4CAF50;
    border-radius: 4px;
}

levelbar.akko-battery block.low {
    background-color: #FF9800;
}

levelbar.akko-mic-meter block.filled {
    background-color: #7C4DFF;
    border-radius: 4px;
}
"""
