from collections import deque

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk

HISTORY = 60     # seconds of history shown


class Graph(Gtk.DrawingArea):
    """Smooth filled area graph with one or more series."""

    def __init__(self, colors, max_value=None, min_scale=1.0, height=60):
        super().__init__()
        self.colors = colors            # list of (r, g, b), one per series
        self.max_value = max_value      # fixed top of the graph, or None = auto
        self.min_scale = min_scale      # smallest auto-scale top
        self.series = [deque([0.0] * HISTORY, maxlen=HISTORY) for _ in colors]
        self._scale = min_scale
        self.set_hexpand(True)
        self.set_content_height(height)
        self.set_draw_func(self._draw)

    def push(self, *values):
        for series, value in zip(self.series, values):
            series.append(float(value))
        self.queue_draw()

    @staticmethod
    def _curve(cr, points):
        cr.move_to(*points[0])
        for (x0, y0), (x1, y1) in zip(points, points[1:]):
            mid = (x0 + x1) / 2
            cr.curve_to(mid, y0, mid, y1, x1, y1)     # smooth S-curve

    def _draw(self, area, cr, width, height):
        if self.max_value is not None:
            top = self.max_value
        else:
            peak = max(max(s) for s in self.series)
            target = max(peak * 1.2, self.min_scale)
            self._scale += (target - self._scale) * 0.5
            top = self._scale

        r, g, b = self.colors[0]
        cr.set_source_rgba(r, g, b, 0.08)             # faint background tint
        cr.rectangle(0, 0, width, height)
        cr.fill()

        step = width / (HISTORY - 1)
        for (r, g, b), series in zip(self.colors, self.series):
            points = [(i * step, height - 2 - min(v / top, 1.0) * (height - 4))
                      for i, v in enumerate(series)]

            self._curve(cr, points)                   # filled area
            cr.line_to(width, height)
            cr.line_to(0, height)
            cr.close_path()
            cr.set_source_rgba(r, g, b, 0.28)
            cr.fill()

            self._curve(cr, points)                   # line on top
            cr.set_source_rgba(r, g, b, 1.0)
            cr.set_line_width(2)
            cr.stroke()