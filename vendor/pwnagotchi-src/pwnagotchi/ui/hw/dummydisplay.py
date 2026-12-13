import logging

import pwnagotchi.ui.fonts as fonts
from pwnagotchi.ui.hw.base import DisplayImpl


class DummyDisplay(DisplayImpl):
    def __init__(self, config):
        super(DummyDisplay, self).__init__(config, 'DummyDisplay')
        self._display = self

    def layout(self):
        width = 480 if 'width' not in self.config else self.config['width']
        height = 720 if 'height' not in self.config else self.config['height']
        if width <= 360 and height <= 200:
            # Cinder's 320x153 panel: keep the upstream face but make it the
            # dominant element on the smaller screen.
            fonts.setup(10, 8, 10, 38, 12, 9)
            face_y = 62
        else:
            fonts.setup(int(height/30), int(height/40), int(height/30), int(height/6), int(height/30), int(height/35))
            face_y = int(width/12)
        self._layout['width'] = width
        self._layout['height'] = height
        self._layout['face'] = (0, face_y)
        self._layout['name'] = (5, int(width/25))
        self._layout['channel'] = (0, 0)
        self._layout['aps'] = (int(width/8), 0)
        self._layout['uptime'] = (width-int(width/12), 0)
        self._layout['line1'] = [0, int(height/32), width, int(height/32)]
        bottom_y = max(0, height - 14)
        self._layout['line2'] = [0, bottom_y - 1, width, bottom_y - 1]
        self._layout['friend_face'] = (0, int(height/10))
        self._layout['friend_name'] = (int(width/12), int(height/10))
        self._layout['shakes'] = (0, bottom_y)
        self._layout['mode'] = (width-int(width/8), bottom_y)
        # Pillow 10+ removed FreeTypeFont.getsize().  Cinder ships Pillow 13.
        lw = max(1, int(fonts.Small.getlength("W")))
        lh = max(1, int(getattr(fonts.Small, "size", 10)))
        self._layout['status'] = {
            'pos': (int(width/48), int(height/3)),
            'font': fonts.status_font(fonts.Small),
            'max': int(width / lw)
        }
        return self._layout

    def initialize(self):
        return

    def render(self, canvas):
        return

    def clear(self):
        return
