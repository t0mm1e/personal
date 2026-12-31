"""red_window: a small red window in the top right corner, for what must not be missed.

https://claude.ai/chat/e4b361b0-6445-3a4d-b3d3-0e0d6836cb92
https://claude.ai/chat/b49febce-ee83-3a23-92b2-a3ff1d2608a4
https://claude.ai/chat/7de6cb58-508a-3a7d-bfad-8ef4f34919ce

It is not a notification, because those stay out of sight while Do Not Disturb is on. It has a title, a text and a
button that closes it. It beeps once, does not take the focus, and stays until it is closed.

An include, for watch_audio_hijack and move_mic_pro:

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "red_window"))
    import red_window

    red_window.show(title, text, tag)    opens it, in place of an older one with the same tag
    red_window.is_open(tag)              is it still there; with a text: and does it still say that
    red_window.hide(tag)                 closes it

The tag tells the windows apart, so it starts with the label of the script: nl.t0mm1e.watch-audio-hijack.popup.
The window is a process of its own, so it stays when the script that opened it has ended. The tag is its last argument.
"""
import re
import subprocess

POPUP = """
ObjC.import("Cocoa");
function run(argv) {
    const app = $.NSApplication.sharedApplication, width = 400, height = 118;
    app.setActivationPolicy(1);  // accessory: no icon in the Dock
    const area = $.NSScreen.screens.objectAtIndex(0).visibleFrame;  // the screen with the menu bar
    const x = area.origin.x + area.size.width - width - 12, y = area.origin.y + area.size.height - height - 12;
    const style = 1 | 128 | 32768;  // titled, does not take the focus, content up to the top edge
    const panel = $.NSPanel.alloc.initWithContentRectStyleMaskBackingDefer(
        $.NSMakeRect(x, y, width, height), style, 2, false);
    panel.titlebarAppearsTransparent = true;
    panel.titleVisibility = 1;  // hidden: a title bar turns grey in a window without the focus
    panel.backgroundColor = $.NSColor.colorWithSRGBRedGreenBlueAlpha(0.76, 0.13, 0.11, 1);
    panel.level = 25;  // above other windows
    panel.hidesOnDeactivate = false;
    panel.movableByWindowBackground = true;
    panel.collectionBehavior = 1 | 256;  // on every space, also next to a full screen app
    const add = (view, x, y, width, height) => {
        view.frame = $.NSMakeRect(x, y, width, height);
        panel.contentView.addSubview(view);
    };
    const label = (text, font) => {
        const field = $.NSTextField.wrappingLabelWithString(text);
        field.font = font;
        field.textColor = $.NSColor.whiteColor;
        return field;
    };
    add(label(argv[0], $.NSFont.boldSystemFontOfSize(16)), 18, 82, width - 36, 22);
    add(label(argv[1], $.NSFont.systemFontOfSize(14)), 18, 12, width - 124, 66);
    add($.NSButton.buttonWithTitleTargetAction("Oké", panel, "close"), width - 92, 14, 76, 30);
    app.finishLaunching;
    panel.orderFrontRegardless;
    $.NSBeep();
    while (panel.isVisible) {
        // 0xffffffff: every kind of event. NSUIntegerMax does not exist here, and then no click reaches the button.
        app.sendEvent(app.nextEventMatchingMaskUntilDateInModeDequeue(
            0xffffffff, $.NSDate.distantFuture, $.NSDefaultRunLoopMode, true));
    }
}
"""


def pattern(tag):
    """For pgrep and pkill: finds the window with this tag, but not a shell that happens to mention it."""
    literal = re.sub(r"[][\\.^$*+?(){}|]", r"\\\g<0>", tag)  # every character of the tag stands for itself
    return f"^/usr/bin/osascript .* {literal}$"


def is_open(tag, text=None):
    """Whether the window with this tag is there. With a text: whether it is there and still says that."""
    command = ["/usr/bin/pgrep", "-lf", pattern(tag)]  # -l with -f: with the arguments, and the text is one of them
    found = subprocess.run(command, stdout=subprocess.PIPE).stdout.decode(errors="replace")
    return bool(found) and (text is None or f" {text} {tag}\n" in found)


def hide(tag):
    subprocess.run(["/usr/bin/pkill", "-f", pattern(tag)])


def show(title, text, tag):
    hide(tag)
    command = ["/usr/bin/osascript", "-l", "JavaScript", "-e", POPUP, title, text, tag]
    quiet = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    # in a session of its own, because launchd ends whatever a job leaves behind
    subprocess.Popen(command, start_new_session=True, **quiet)
