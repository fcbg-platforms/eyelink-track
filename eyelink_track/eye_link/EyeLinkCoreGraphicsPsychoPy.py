"""
Copyright (C) 2018-2021 SR Research Ltd.

This program is free software; you can redistribute it and/or modify
it under the terms of the GNU General Public License as published by
the Free Software Foundation; either version 2 of the License, or (at
your option) any later version.
This program is distributed in the hope that it will be useful, but
WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY
or FITNESS FOR A PARTICULAR PURPOSE.  See the GNU General Public License
for more details.
You should have received a copy of the GNU General Public License along with
this program; if not, write to the Free Software Foundation, Inc., 51
Franklin Street, Fifth Floor, Boston, MA  02110-1301, USA.

Last updated on 5/13/2021
"""

import array
import os
import platform
import string
import sys
import time

import numpy
import psychopy
import pylink
import stimuli
from PIL import Image, ImageDraw
from psychopy import core, event, logging, visual
from psychopy.tools.coordinatetools import pol2cart

from ..utils.logs import logger

# Show only critical log message in the console
logging.console.setLevel(logging.CRITICAL)


class EyeLinkCoreGraphicsPsychoPy(pylink.EyeLinkCustomDisplay):
    """Constructor for Custom EyeLinkCoreGraphics.

    tracker: an EyeLink instance (connection)
    win: the Psychopy display we use for stimulus presentation
    """

    def __init__(self, tracker, win):
        pylink.EyeLinkCustomDisplay.__init__(self)

        self._version = "2021.3.31"
        self._last_updated = "2026.10.30"

        # Triggers on calibration dots
        self._cal_trigger_map = None
        # self._trigger_port = None
        self._trigger = None

        # Photodiode patch, pulsed for _pd_frames frames at each target onset and at
        # the start trigger (None = disabled). _pd_left counts the frames left in the
        # current pulse.
        self._photodiode = None
        self._pd_frames = 2
        self._pd_left = 0
        self._pd_active = False
        # Start trigger time (time.perf_counter), origin of T_REL_MS in the messages
        self._t0 = None
        # Keys not passed to the tracker (e.g. repeated scanner trigger keys)
        self._ignored_keys = set()
        # Keys pressed automatically once the tracker is in its setup menu
        self._setup_keys = []
        self._setup_keys_deadline = 0.0
        self._setup_menu_since = None  # when the setup menu was first seen
        self._setup_keys_tries = 0
        self._setup_keys_last = 0.0  # when the keys were last pressed
        self._setup_last_mode = None  # last tracker mode seen, for diagnostics
        self._image_shown = False  # set when the tracker starts the camera image
        # Optional callable(event, t, **fields) logging display/trigger timings
        self._timing = None

        # Calibration background color and target color
        self._backgroundColor = win.color
        self._foregroundColor = "black"

        # Get the major version # for PsychoPy, from version 2021.1.4
        # The major version is the year of release
        self._psychopyVer = int(psychopy.__version__.split(".")[0])

        self._display = win
        self._display.mouseVisible = False  # set mouse cursor invisible

        self._display.autoLog = False  # disable windows msg logging
        self._w, self._h = win.size

        # Forcing the screen units to 'pix'
        self._units = win.units
        if self._units != "pix":
            self._display.setUnits("pix")

        # Camera image set up
        self._imagebuffer = array.array("I")
        self._pal = None  # color palette to use for camera image drawing
        self._size = (384, 320)

        # Initial setup for the mouse
        self._mouse = event.Mouse(False)
        self.last_mouse_state = -1

        # Image title & calibration instructions
        self._msgHeight = self._size[1] / 16.0
        __title_pos__ = (0, -self._size[1] / 2 - self._msgHeight)
        self._title = visual.TextStim(
            self._display,
            "",
            height=self._msgHeight,
            color=[1, 1, 1],
            pos=__title_pos__,
            wrapWidth=self._w,
            units="pix",
        )

        calib_instruction = (
            "Enter: Show/Hide camera image\n"
            + "Left/Right: Switch camera view\n"
            + "C: Calibration\n"
            + "V: Validation\n"
            + "O: Start Recording\n"
            + "+=/-: CR threshold\n"
            + "Up/Down: Pupil threshold\n"
            + "Alt+arrows: Search limit"
        )
        __calibInst_pos__ = (20 - self._w / 2, self._h / 2 - 20)
        self._calibInst = visual.TextStim(
            self._display,
            height=self._msgHeight,
            color=[1, 1, 1],
            pos=__calibInst_pos__,
            units="pix",
            text=calib_instruction,
        )

        # Show some instruction to let the experimenter know that the tracker
        # is running in mouse simulation mode
        __mouse_sim_msg__ = (
            "Simulating gaze using the mouse\n\n" + "NO CAMERA IMAGE IS AVAILABLE"
        )
        self._msgMouseSim = visual.TextStim(
            self._display,
            height=self._msgHeight,
            color=[1, 1, 1],
            units="pix",
            text=__mouse_sim_msg__,
        )
        # Use an empty square to mark the camera image, when the tracker is
        # running in mouse simulation mode
        self._camImgRect = visual.Rect(
            self._display,
            width=self._size[0],
            height=self._size[1],
            lineColor=[1, 1, 1],
            units="pix",
        )

        # alignHoriz and alignVert were deprecated from version 2021
        # (also know as PsychoPy 3.3),
        # Use anchorHoriz & anchorVer for text formatting instead
        if self._psychopyVer > 3:
            self._calibInst.alignText = "left"
            self._calibInst.anchorHoriz = "left"
            self._calibInst.anchorVert = "top"
        else:
            self._calibInst.alignHoriz = "left"
            self._calibInst.alignVert = "top"

        # Configure the calibration target
        self._targetSize = self._w / 64.0  # default size 1/64 of screen width
        # Target could be 'circle', 'picture', 'spiral', 'movie'
        self._calTarget = "circle"
        # A switch to turn on/off the animated target
        self._animatedTarget = False
        self._movieTarget = None
        self._pictureTarget = None

        # A reference to the tracker connection
        self._tracker = tracker

        # The tracker is running in mouse simulation mode?
        self._mouse_simulation = False
        self.imgResize = None

    def __str__(self):
        """Overwrite __str__ to show information about the CoreGraphicsPsychoPy lib."""
        return (
            "Using the EyeLinkCoreGraphicsPsychoPy library, "
            + f"version {self._version}, last updated on {self._last_updated}"
        )

    def fixMacRetinaDisplay(self):
        """Fix macOS retina display issue."""
        # Resolution fix for Mac retina displays
        if "Darwin" in platform.system():
            self._w = int(self._w / 2.0)
            self._h = int(self._h / 2.0)
            self._calibInst.pos = (20 - self._w / 2, self._h / 2 - 20)

    def getForegroundColor(self):
        """Get the foreground color."""
        return self._foregroundColor

    def getBackgroundColor(self):
        """Get the foreground color."""
        return self._backgroundColor

    def setCalibrationTriggers(self, mapping, trigger_port, trigger=None):
        """Set the trigger codes and the port sending them.

        If trigger is provided (an object with a signal(value) method), it is used
        instead of opening trigger_port, e.g. a mock parallel port.
        """
        self._cal_trigger_map = mapping
        # self._trigger_port = trigger_port
        if trigger is None:
            trigger = stimuli.trigger.ParallelPortTrigger(trigger_port)
        self._trigger = trigger

    def setTimingLog(self, timing):
        """Set a callable(event, t, **fields) receiving display and trigger times."""
        self._timing = timing

    def _log_timing(self, event, t, **fields):
        if self._timing is not None:
            self._timing(event, t, **fields)

    def getInputPinReader(self, pin):
        """Return a function reading an input (status) pin of the trigger LPT port.

        The port opened for the calibration triggers is reused: opening the same
        parallel port a second time would require claiming it while this object
        holds it.

        Parameters
        ----------
        pin : int
            One of the status pins 10, 11, 12, 13, 15.
        """
        if pin not in (10, 11, 12, 13, 15):
            raise ValueError(
                f"TTL input pin must be a status pin (10, 11, 12, 13, 15), got {pin}."
            )
        port = getattr(self._trigger, "_port", None)
        if getattr(self._trigger, "port_type", None) != "pport" or not hasattr(
            port, "readPin"
        ):
            raise RuntimeError(
                "Reading a TTL requires the calibration triggers to use a built-in "
                "parallel port (LPT_ADDRESS in config.py)."
            )
        return lambda: port.readPin(pin)

    def sendCode(self, value):
        """Send a code on the trigger port now, outside of a calibration target.

        stimuli drops a code sent while the previous one is still on the pins (e.g.
        the --loopback start TTL), so the end of that pulse is awaited first.

        Returns
        -------
        t_lpt : float
            time.perf_counter() once the code is written.
        """
        future = getattr(self._trigger, "_future", None)
        if future is not None:
            future.result(timeout=1.0)
        self._trigger.signal(value)
        return time.perf_counter()

    def setPhotodiode(self, size, corner="top-right", color=(1, 1, 1), frames=2):
        """Pulse a photodiode patch in a screen corner at each target onset.

        The patch is drawn in the same flip as the calibration/validation/drift-check
        target (so it shares the flip with the TTL sent via callOnFlip) and stays on
        for ``frames`` frames, while the target stays on screen.

        Parameters
        ----------
        size : int
            Side of the square patch, in pixels.
        corner : str
            One of "top-left", "top-right", "bottom-left", "bottom-right". Must match
            where the sensor is mounted.
        color :
            Patch color during the pulse (PsychoPy rgb, -1..1).
        frames : int
            Duration of the pulse, in frames (screen refreshes).
        """
        if not isinstance(frames, int) or frames < 1:
            raise ValueError(f"frames must be a positive integer, got {frames!r}.")
        self._pd_frames = frames
        valid = ("top-left", "top-right", "bottom-left", "bottom-right")
        if corner not in valid:
            raise ValueError(f"corner must be one of {valid}, got {corner!r}.")
        vert, horiz = corner.split("-")
        # Window units are forced to 'pix' with the origin at the screen center
        x = (self._w - size) / 2.0 * (1 if horiz == "right" else -1)
        y = (self._h - size) / 2.0 * (1 if vert == "top" else -1)
        self._photodiode = visual.Rect(
            self._display,
            width=size,
            height=size,
            pos=(x, y),
            fillColor=color,
            lineColor=color,
            units="pix",
            autoLog=False,
        )

    def _start_photodiode_pulse(self):
        """Start a pulse: the patch is drawn for the next _pd_frames frames."""
        if self._photodiode is not None:
            self._pd_left = self._pd_frames
            self._pd_active = True

    def _draw_photodiode(self):
        """Draw the patch into the back buffer if a pulse is running.

        Returns True if the patch was drawn (one frame of the pulse used).
        """
        if self._photodiode is None or self._pd_left <= 0:
            return False
        self._photodiode.draw()
        self._pd_left -= 1
        return True

    def _end_photodiode_pulse(self, t):
        """Log the flip that removed the patch, once per pulse."""
        if self._pd_active:
            self._pd_active = False
            self._log_timing("PHOTODIODE_OFF", t)

    def _finish_photodiode_pulse(self, draw_content):
        """Flip the remaining frames of the pulse, then one frame without the patch.

        draw_content() redraws what stays on screen (e.g. the target) on each frame.
        """
        if not self._pd_active:
            return
        while self._pd_left > 0:
            draw_content()
            self._draw_photodiode()
            self._display.flip()
        draw_content()
        self._display.flip()
        self._end_photodiode_pulse(time.perf_counter())

    def flashPhotodiode(self, message="START_PHOTODIODE"):
        """Pulse the photodiode patch alone on screen, if enabled.

        The message, with T_REL_MS if the time origin is set, is sent to the tracker
        right after the flip showing the patch.

        Returns
        -------
        t_flip : float | None
            time.perf_counter() right after the flip showing the patch, or None if
            the photodiode is disabled.
        """
        if self._photodiode is None:
            return None
        self._start_photodiode_pulse()
        self._draw_photodiode()
        self._display.flip()
        t_flip = time.perf_counter()
        if self._t0 is not None:
            message += f" T_REL_MS={(t_flip - self._t0) * 1000:.3f}"
        self._tracker.sendMessage(message)
        self._log_timing("FLASH_ON", t_flip)
        self._finish_photodiode_pulse(lambda: None)
        return t_flip

    def setTimeZero(self, t0):
        """Set the time origin (time.perf_counter) of T_REL_MS in the messages."""
        self._t0 = t0

    def setIgnoredKeys(self, keys):
        """Set PsychoPy key names that are not passed to the tracker."""
        self._ignored_keys = set(keys)

    def pressKeysInSetup(
        self, keys, timeout=10.0, settle=0.3, retry_after=1.0, max_tries=3
    ):
        """Press keys (PsychoPy names) once the tracker is in its setup menu.

        E.g. "return" shows the camera image and the menu without the experimenter
        pressing Enter. The keys are pressed ``settle`` seconds after the setup menu
        is first seen, and never while a calibration target is shown. If "return" is
        among them, they are pressed again every ``retry_after`` seconds, up to
        ``max_tries`` times, until the tracker starts the camera image. Pending keys
        are dropped after ``timeout`` seconds.
        """
        self._setup_keys = list(keys)
        self._setup_keys_deadline = time.perf_counter() + timeout
        self._setup_settle = settle
        self._setup_retry_after = retry_after
        self._setup_max_tries = max_tries
        self._setup_menu_since = None
        self._setup_keys_tries = 0
        self._setup_keys_last = 0.0
        self._setup_last_mode = None
        self._image_shown = False

    @staticmethod
    def _in_setup_menu(mode):
        """Return True in the setup menu, False during targets or recording."""
        busy = pylink.IN_TARGET_MODE | pylink.IN_DRIFTCORR_MODE | pylink.IN_RECORD_MODE
        return bool(mode & pylink.IN_SETUP_MODE) and not mode & busy

    def _pop_setup_keys(self):
        """Return the setup keys to press now, as (keycode, modifier)."""
        if not self._setup_keys:
            return []
        now = time.perf_counter()
        keys = self._setup_keys
        confirm = "return" in keys  # Enter must start the camera image
        if confirm and self._image_shown:
            logger.info("Camera image shown after %i Enter(s).", self._setup_keys_tries)
            self._setup_keys = []
            return []
        if self._setup_keys_deadline < now:
            logger.warning(
                "Tracker setup menu not reached, keys %s pressed %i time(s) "
                "(last tracker mode: %s).",
                keys,
                self._setup_keys_tries,
                self._setup_last_mode,
            )
            self._setup_keys = []
            return []
        mode = self._tracker.getCurrentMode()
        self._setup_last_mode = mode
        if not self._in_setup_menu(mode):
            self._setup_menu_since = None
            return []
        if self._setup_menu_since is None:
            self._setup_menu_since = now
        if now - self._setup_menu_since < self._setup_settle:
            return []  # let the tracker finish opening the menu
        waiting = now - self._setup_keys_last < self._setup_retry_after
        if self._setup_keys_tries and waiting:
            return []  # wait for the camera image
        if self._setup_keys_tries >= self._setup_max_tries:
            logger.warning(
                "Camera image not shown after %i Enter(s) (tracker mode: %s); press "
                "Enter in the setup menu.",
                self._setup_keys_tries,
                mode,
            )
            self._setup_keys = []
            return []
        self._setup_keys_tries += 1
        self._setup_keys_last = now
        self._log_timing(
            "SETUP_KEYS",
            now,
            keys=",".join(keys),
            attempt=self._setup_keys_tries,
            mode=mode,
        )
        logger.info(
            "Pressed %s in the tracker setup (attempt %i, tracker mode %s).",
            keys,
            self._setup_keys_tries,
            mode,
        )
        if not confirm:
            self._setup_keys = []
        no_modifier = {"alt": False, "ctrl": False, "shift": False}
        return [(key, dict(no_modifier)) for key in keys]

    def setCalibrationColors(self, foreground_color, background_color):
        """Set calibration background and foreground colors.

        Parameters
        ----------
        foreground_color :
            foreground color for the calibration target
        background_color :
            calibration background.
        """
        self._foregroundColor = foreground_color
        self._backgroundColor = background_color

        # Update the color of the visual elements
        self._title.color = foreground_color
        self._calibInst.color = foreground_color
        self._display.color = background_color
        self._msgMouseSim.color = foreground_color
        self._camImgRect.lineColor = foreground_color

    def setTargetSize(self, size):
        """Set calibration target size in pixels."""
        self._targetSize = size

    def setTargetType(self, type):  # noqa: A002
        """Set calibration target size in pixels.

        Parameters
        ----------
        type: "circle" (default), "picture", "movie", "spiral"
        """
        self._calTarget = type

    def setMovieTarget(self, movie_target):
        """Set the movie file to use as the calibration target."""
        self._movieTarget = movie_target

    def setPictureTarget(self, picture_target):
        """Set the movie file to use as the calibration target."""
        self._pictureTarget = picture_target

    def update_cal_target(self):
        """Make sure target stimuli is in memory when being used by draw_cal_target."""
        if self._calTarget == "picture":
            if self._pictureTarget is None:
                print("ERROR: Provide a picture as the calibration target")  # noqa: T201
                core.quit()
                sys.exit()
            else:
                if os.path.exists(self._pictureTarget):
                    self._calibTar = visual.ImageStim(
                        self._display, self._pictureTarget
                    )
                else:
                    print(f"ERROR: Picture {self._pictureTarget} not found.")  # noqa: T201
                    self._display.close()
                    core.quit()
        elif self._calTarget == "spiral":
            thetas = numpy.arange(0, 1440, 10)
            N = len(thetas)
            radii = numpy.linspace(0, 1.0, N) * self._targetSize
            x, y = pol2cart(theta=thetas, radius=radii)
            xys = numpy.array([x, y]).transpose()
            self._calibTar = visual.ElementArrayStim(
                self._display,
                nElements=N,
                sizes=self._targetSize,
                sfs=3.0,
                xys=xys,
                oris=-thetas,
            )

        elif self._calTarget == "movie":
            if self._movieTarget is None:
                print("ERROR: Provide a movie clip as the calibration target")  # noqa: T201
                core.quit()
            else:
                if os.path.exists(self._movieTarget):
                    self._calibTar = visual.MovieStim3(
                        self._display,
                        self._movieTarget,
                        noAudio=False,
                        loop=True,
                    )
                else:
                    print(f"ERROR: Movie {self._movieTarget} not found")  # noqa: T201
                    self._display.close()
                    core.quit()
        else:  # Use the default target 'circle'
            self._tarOuter = visual.GratingStim(
                self._display,
                tex="none",
                mask="circle",
                size=self._targetSize,
                color=self._foregroundColor,
                units="pix",
            )
            self._tarInner = visual.GratingStim(
                self._display,
                tex="none",
                mask="circle",
                size=self._targetSize / 2,
                color=self._backgroundColor,
                units="pix",
            )

    def setup_cal_display(self):
        """Set up the calibration display before entering the calibration/validation."""
        self._display.clearBuffer()

        self._calibInst.autoDraw = True
        self._animatedTarget = False
        self.update_cal_target()

    def clear_cal_display(self):
        """Clear the calibration display."""
        self._calibInst.autoDraw = False
        self._title.autoDraw = False
        self._msgMouseSim.autoDraw = False
        self._camImgRect.autoDraw = False

        self._display.color = self._backgroundColor
        self._display.flip()
        self._display.color = self._backgroundColor

    def exit_cal_display(self):
        """Exit the calibration/validation routine.

        Set the screen units to the original one used by the user.
        """
        self._display.setUnits(self._units)
        self._animatedTarget = False
        self.clear_cal_display()

    def record_abort_hide(self):
        """This function is called if aborted."""  # noqa: D401, D404

    def erase_cal_target(self):
        """Erase the calibration/validation & drift-check target."""
        try:
            self._calibTar.pause()
        except Exception:
            pass
        self.clear_cal_display()  # this flip removes the target and photodiode patch
        t_off = time.perf_counter()
        self._pd_left = 0  # target erased before the end of the pulse
        self._end_photodiode_pulse(t_off)
        self._log_timing("TARGET_OFF", t_off)
        self._animatedTarget = False
        self._display.flip()

    def draw_cal_target(self, x, y):
        """Draw the calibration/validation & drift-check target."""
        self._calibInst.autoDraw = False

        self.clear_cal_display()
        xVis = x - self._w / 2.0
        yVis = self._h / 2.0 - y

        trigger_value = self._get_trigger_for_position(x, y)

        # Update the target position
        if self._calTarget == "circle":
            self._tarOuter.pos = (xVis, yVis)
            self._tarInner.pos = (xVis, yVis)
        elif self._calTarget == "spiral":
            self._calibTar.fieldPos = (xVis, yVis)
        else:
            if self._calibTar is not None:
                self._calibTar.pos = (xVis, yVis)

        # Handle the drawing
        self._display.callOnFlip(self._send_cal_trigger, x, y, trigger_value)
        self._start_photodiode_pulse()
        if self._calTarget in ["spiral", "movie"]:
            # Hand over drawing to get_input_key(), which also runs the pulse
            self._animatedTarget = True
            if self._calTarget == "movie":
                if self._calibTar is not None:
                    self._calibTar.play()
        else:
            self._draw_static_target()
            self._draw_photodiode()
            self._display.flip()  # target onset, LPT code sent on this flip
            # keep the patch for the rest of the pulse, then the target alone
            self._finish_photodiode_pulse(self._draw_static_target)

    def _draw_static_target(self):
        """Draw the circle or picture target into the back buffer."""
        if self._calTarget == "picture":
            self._calibTar.draw()
        else:
            self._tarOuter.draw()
            self._tarInner.draw()

    def _send_cal_trigger(self, x, y, value):
        # Called right after the flip showing the target (callOnFlip)
        t_flip = time.perf_counter()
        self._trigger.signal(value)
        t_lpt = time.perf_counter()
        self._log_timing("TARGET_ON", t_flip, code=value, x=x, y=y)
        self._log_timing("LPT_OUT", t_lpt, code=value)
        msg = f"CAL_DOT_{value} X={x} Y={y}"
        if self._t0 is not None:
            msg += f" T_REL_MS={(t_flip - self._t0) * 1000:.3f}"
        self._tracker.sendMessage(msg)
        print(msg)

    def _get_trigger_for_position(self, x, y, grid=(3,3)):
        if self._cal_trigger_map is not None:
            width, height = self._display.size
            n_rows, n_cols = grid

            if n_rows < 1 or n_cols < 1:
                raise ValueError("n_rows and n_cols must be positive")

            col = min(n_cols - 1, max(0, int(n_cols * x / self._w)))
            row = min(n_rows - 1, max(0, int(n_rows * y / self._h)))

            # Trigger values
            return self._cal_trigger_map[(row,col)]
        return None


    def getColorFromIndex(self, colorindex):
        """Return psychopy colors for elements in the camera image."""
        if colorindex == pylink.CR_HAIR_COLOR:
            return (255, 255, 255)
        elif colorindex == pylink.PUPIL_HAIR_COLOR:
            return (255, 255, 255)
        elif colorindex == pylink.PUPIL_BOX_COLOR:
            return (0, 255, 0)
        elif colorindex == pylink.SEARCH_LIMIT_BOX_COLOR:
            return (255, 0, 0)
        elif colorindex == pylink.MOUSE_CURSOR_COLOR:
            return (255, 0, 0)
        else:
            return (128, 128, 128)

    def draw_line(self, x1, y1, x2, y2, colorindex):
        """Draw a line. This is used for drawing crosshairs/squares."""
        color = self.getColorFromIndex(colorindex)

        if self._size[0] > 192:
            w, h = self._img.im.size
            x1 = int((float(x1) / 192) * w)
            x2 = int((float(x2) / 192) * w)
            y1 = int((float(y1) / 160) * h)
            y2 = int((float(y2) / 160) * h)

        # draw the line
        if not any([x < 0 for x in [x1, x2, y1, y2]]):
            self._img.line([(x1, y1), (x2, y2)], color)

    def draw_lozenge(self, x, y, width, height, colorindex):
        """Draw a lozenge to show the defined search limits.

        (x,y) is top-left corner of the bounding box.
        """
        color = self.getColorFromIndex(colorindex)

        if self._size[0] > 192:
            w, h = self._img.im.size
            x = int((float(x) / 192) * w)
            y = int((float(y) / 160) * h)
            width = int((float(width) / 192) * w)
            height = int((float(height) / 160) * h)

        if width > height:
            rad = int(height / 2.0)
            if rad == 0:
                return
            else:
                self._img.line([(x + rad, y), (x + width - rad, y)], color, 1)
                self._img.line(
                    [(x + rad, y + height), (x + width - rad, y + height)],
                    color,
                    1,
                )
                self._img.arc([x, y, x + rad * 2, y + rad * 2], 90, 270, color, 1)
                self._img.arc(
                    [x + width - rad * 2, y, x + width, y + height],
                    270,
                    90,
                    color,
                    1,
                )
        else:
            rad = int(width / 2.0)
            if rad == 0:
                return
            else:
                self._img.line([(x, y + rad), (x, y + height - rad)], color, 1)
                self._img.line(
                    [(x + width, y + rad), (x + width, y + height - rad)],
                    color,
                    1,
                )
                self._img.arc([x, y, x + rad * 2, y + rad * 2], 180, 360, color, 1)
                self._img.arc(
                    [x, y + height - rad * 2, x + rad * 2, y + height],
                    0,
                    180,
                    color,
                    1,
                )

    def get_mouse_state(self):
        """Get the current mouse position and status."""
        w, h = self._display.size
        X, Y = self._mouse.getPos()
        mX = (X + w / 2.0) / w * self._size[0] / 2.0
        mY = (h / 2.0 - Y) / h * self._size[1] / 2.0

        state = self._mouse.getPressed()[0]

        return ((mX, mY), state)

    def get_input_key(self):
        """This function will be constantly pooled.

        Update the stimuli here is you need dynamic calibration target.
        """  # noqa: D401, D404
        # This function is constantly checked by the API,
        # so we could update the gabor here
        if self._animatedTarget:
            if self._calTarget == "spiral":
                self._calibTar.phases -= 0.02
            self._calibTar.draw()
            drawn = self._draw_photodiode()
            self._display.flip()
            if not drawn:
                self._end_photodiode_pulse(time.perf_counter())

        ky = []
        pressed = self._pop_setup_keys() + list(event.getKeys(modifiers=True))
        for keycode, modifier in pressed:
            if keycode in self._ignored_keys:
                continue
            self._display.mouseVisible = False  # set mouse cursor invisible
            k = pylink.JUNK_KEY
            if keycode == "f1":
                k = pylink.F1_KEY
            elif keycode == "f2":
                k = pylink.F2_KEY
            elif keycode == "f3":
                k = pylink.F3_KEY
            elif keycode == "f4":
                k = pylink.F4_KEY
            elif keycode == "f5":
                k = pylink.F5_KEY
            elif keycode == "f6":
                k = pylink.F6_KEY
            elif keycode == "f7":
                k = pylink.F7_KEY
            elif keycode == "f8":
                k = pylink.F8_KEY
            elif keycode == "f9":
                k = pylink.F9_KEY
            elif keycode == "f10":
                k = pylink.F10_KEY
            elif keycode == "pageup":
                k = pylink.PAGE_UP
            elif keycode == "pagedown":
                k = pylink.PAGE_DOWN
            elif keycode == "up":
                k = pylink.CURS_UP
            elif keycode == "down":
                k = pylink.CURS_DOWN
            elif keycode == "left":
                k = pylink.CURS_LEFT
            elif keycode == "right":
                k = pylink.CURS_RIGHT
            elif keycode == "backspace":
                k = ord("\b")
            elif keycode == "return":
                k = pylink.ENTER_KEY
                # Probe the tracker to see if it's "simulating gaze with mouse"
                # If so, show a warning to experimenter
                if self._tracker.getCurrentMode() == pylink.IN_SETUP_MODE:
                    self._tracker.readRequest("aux_mouse_simulation")
                    pylink.pumpDelay(50)
                    if self._tracker.readReply() == "1":
                        self._msgMouseSim.autoDraw = True
                        self._camImgRect.autoDraw = True
                        self._calibInst.autoDraw = True
                        self._display.flip()
            elif keycode == "space":
                k = ord(" ")
            elif keycode == "escape":
                k = 27
            elif keycode == "tab":
                k = ord("\t")
            elif keycode in string.ascii_letters:
                k = ord(keycode)
            elif k == pylink.JUNK_KEY:
                k = 0

            # Plus/equal & minux signs for CR adjustment
            if keycode in ["num_add", "equal"]:
                k = ord("+")
            if keycode in ["num_subtract", "minus"]:
                k = ord("-")

            # Handles key modifier, we can send Ctrl-C, Alt-F4
            # to break out trials, or terminate tasks
            if modifier["alt"] is True:
                mod = 256
            elif modifier["ctrl"] is True:
                mod = 64
            elif modifier["shift"] is True:
                mod = 1
            else:
                mod = 0

            ky.append(pylink.KeyInput(k, mod))

        return ky

    def exit_image_display(self):
        """Clear the camera image."""
        self._calibInst.autoDraw = True
        self._title.autoDraw = False
        self._msgMouseSim.autoDraw = False
        self._camImgRect.autoDraw = False
        self._display.flip()

    def alert_printf(self, msg):
        """Print error messages."""
        print("Error: " + msg)  # noqa: T201

    def setup_image_display(self, width, height):
        """Set up the camera image, for newer APIs.

        The size is 384 x 320 pixels.
        """
        if not self._image_shown:
            self._image_shown = True
            self._log_timing("CAMERA_IMAGE_ON", time.perf_counter())
        self.last_mouse_state = -1
        self._calibInst.autoDraw = True
        self._title.autoDraw = True
        self._msgMouseSim.autoDraw = False
        self._camImgRect.autoDraw = False

        self._size = (width, height)

        return 1

    def image_title(self, text):
        """Draw title text below the camera image."""
        if self.imgResize is not None:
            im_w, im_h = self.imgResize.size
            self._title.pos = (0, -im_h / 2.0 - self._msgHeight)
        else:
            self._title.pos = (0, -self._size[1] / 2 - self._msgHeight)
        self._title.text = text

    def draw_image_line(self, width, line, totlines, buff):
        """Display image pixel by pixel, line by line."""
        i = 0
        for i in range(width):
            try:
                self._imagebuffer.append(self._pal[buff[i]])
            except Exception:
                pass

        if line == totlines:
            bufferv = self._imagebuffer.tobytes()
            img = Image.frombytes("RGBX", (width, totlines), bufferv)
            self._img = ImageDraw.Draw(img)
            self.draw_cross_hair()
            self.imgResize = img.resize((width * 2, totlines * 2))
            imgResizeVisual = visual.ImageStim(
                self._display, image=self.imgResize, units="pix"
            )
            imgResizeVisual.draw()
            # Change the position of the camera title
            self._title.pos = (0, -totlines * 2 / 2.0 - self._msgHeight)
            self._display.flip()
            self._imagebuffer = array.array("I")

    def set_image_palette(self, r, g, b):
        """For a set of RGB colors, create a list of 24bit int representing the pallet.

        i.e., RGB of (1,64,127) would be saved as 82047,
        or the number 00000001 01000000 011111111
        """
        self._imagebuffer = array.array("I")

        sz = len(r)
        i = 0
        self._pal = []
        while i < sz:
            rf = int(b[i])
            gf = int(g[i])
            bf = int(r[i])
            self._pal.append((rf << 16) | (gf << 8) | (bf))
            i = i + 1

    def play_beep(*args, **kwargs):
        """Dummy play_beep method."""  # noqa: D401
