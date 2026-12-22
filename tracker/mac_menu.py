"""macOS menu bar item: a ring and remaining % per tool, with the details in its menu.

AppKit calls in here never touch Tk. Menu clicks go into `clicks`, which the widget empties from
its own loop. Creating MenuBar raises ImportError when PyObjC is missing (running from source)."""
from collections import deque

import objc
from AppKit import (NSApplication, NSAttributedString, NSBezierPath, NSColor, NSFont, NSFontAttributeName,
                    NSForegroundColorAttributeName, NSImage, NSMenu, NSMenuItem, NSMutableAttributedString,
                    NSStatusBar, NSTextAttachment, NSVariableStatusItemLength, NSView)
from Foundation import NSMakePoint, NSMakeRect, NSMakeSize, NSObject

WIDTH, PAD = 300, 14
BAR = WIDTH - 2 * PAD


def _color(value):
    if value == "critical":
        return NSColor.systemRedColor()
    r, g, b = (int(value[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return NSColor.colorWithSRGBRed_green_blue_alpha_(r, g, b, 1)


def _text(text, size, color, bold=False):
    font = NSFont.monospacedDigitSystemFontOfSize_weight_(size, .3 if bold else 0)
    return NSAttributedString.alloc().initWithString_attributes_(
        text, {NSFontAttributeName: font, NSForegroundColorAttributeName: color})


def _ring(left, color):
    def draw(rect):
        path = NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(2, 2, 11, 11))
        path.setLineWidth_(2.5)
        NSColor.grayColor().colorWithAlphaComponent_(.45).setStroke()
        path.stroke()
        if left > 0:
            arc = NSBezierPath.bezierPath()
            arc.appendBezierPathWithArcWithCenter_radius_startAngle_endAngle_clockwise_(
                NSMakePoint(7.5, 7.5), 5.5, 90, 90 - 360 * min(left, .9999), True)
            arc.setLineWidth_(2.5)
            _color(color).setStroke()
            arc.stroke()
        return True
    return NSImage.imageWithSize_flipped_drawingHandler_(NSMakeSize(15, 15), False, draw)


class _Details(NSView):
    def initWithSections_(self, sections):
        self = objc.super(_Details, self).initWithFrame_(NSMakeRect(0, 0, WIDTH, 10))
        if self is not None:
            self.sections = sections
            height = 6 + sum(24 + 32 * len(s["rows"]) + 17 * len(s["notes"]) + 6 for s in sections)
            self.setFrameSize_(NSMakeSize(WIDTH, height))
        return self

    def isFlipped(self):
        return True

    def drawRect_(self, rect):
        ink, dim = NSColor.labelColor(), NSColor.secondaryLabelColor()
        y = 6
        for s in self.sections:
            _color(s["color"]).setFill()
            NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(PAD, y + 5, 8, 8)).fill()
            name = _text(s["name"], 13, ink, True)
            name.drawAtPoint_(NSMakePoint(PAD + 15, y))
            if s["plan"]:
                _text(s["plan"], 11, dim).drawAtPoint_(NSMakePoint(PAD + 23 + name.size().width, y + 2))
            y += 24
            for row in s["rows"]:
                label = _text(row["label"], 12, ink)
                label.drawAtPoint_(NSMakePoint(PAD, y))
                _text(row["note"], 12, dim).drawAtPoint_(NSMakePoint(PAD + 8 + label.size().width, y))
                value = _text(f"{row['left']:.0f}%", 12, _color("critical") if row["color"] == "critical" else ink, True)
                value.drawAtPoint_(NSMakePoint(WIDTH - PAD - value.size().width, y))
                self.bar_at_(row, y + 20)
                y += 32
            for note in s["notes"]:
                _text(note, 11, dim).drawAtPoint_(NSMakePoint(PAD, y))
                y += 17
            y += 6

    @objc.python_method
    def bar_at_(self, row, y):
        NSColor.labelColor().colorWithAlphaComponent_(.15).setFill()
        NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(PAD, y, BAR, 4), 2, 2).fill()
        if row["left"] > 0:
            _color(row["color"]).setFill()
            width = max(4, BAR * min(1, row["left"] / 100))
            NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(PAD, y, width, 4), 2, 2).fill()
        if row["pace"] is not None:
            NSColor.labelColor().setFill()
            NSBezierPath.fillRect_(NSMakeRect(PAD + BAR * row["pace"] - 1, y - 3, 2, 10))


class _Target(NSObject):
    def clicked_(self, item):
        self.clicks.append(item.representedObject())


class MenuBar:
    def __init__(self):
        NSApplication.sharedApplication()
        self.clicks = deque()
        self.target = _Target.alloc().init()
        self.target.clicks = self.clicks
        self.item = NSStatusBar.systemStatusBar().statusItemWithLength_(NSVariableStatusItemLength)
        self.item.setAutosaveName_("token-tracker")
        self.menu = NSMenu.alloc().init()
        self.menu.setAutoenablesItems_(False)
        self.item.setMenu_(self.menu)

    def update(self, entries, sections, actions, summary):
        """entries: [(remaining share or None, colour, text)]; actions: [(key or None, title)]."""
        title = NSMutableAttributedString.alloc().init()
        for i, (left, color, text) in enumerate(entries):
            if i:
                title.appendAttributedString_(_text("  ", 12, NSColor.labelColor()))
            if left is not None:
                ring = NSTextAttachment.alloc().init()
                ring.setImage_(_ring(left, color))
                ring.setBounds_(NSMakeRect(0, -3, 15, 15))
                title.appendAttributedString_(NSAttributedString.attributedStringWithAttachment_(ring))
            ink = _color("critical") if color == "critical" else NSColor.labelColor()
            title.appendAttributedString_(_text(" " + text, 12, ink))
        button = self.item.button()
        button.setAttributedTitle_(title)
        button.setToolTip_(summary)
        button.setAccessibilityLabel_(summary)

        self.menu.removeAllItems()
        if sections:
            details = NSMenuItem.alloc().init()
            details.setView_(_Details.alloc().initWithSections_(sections))
            self.menu.addItem_(details)
            self.menu.addItem_(NSMenuItem.separatorItem())
        for key, text in actions:
            item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(text, "clicked:" if key else None, "")
            item.setTarget_(self.target)
            item.setRepresentedObject_(key)
            item.setEnabled_(bool(key))
            self.menu.addItem_(item)

    def placed(self):
        """Whether macOS gave the item a place; it can refuse one without any error."""
        window = self.item.button().window()
        return window is not None and window.frame().size.height > 0

    def remove(self):
        NSStatusBar.systemStatusBar().removeStatusItem_(self.item)
