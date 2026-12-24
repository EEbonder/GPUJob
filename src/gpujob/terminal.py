"""Small controller-only menu controls. Curses owns the screen and terminal modes."""
import os, shutil, unicodedata
from messages import tr


class Back(Exception):
    pass


class Plain(Exception):
    pass


def pad(text, width):
    return text + " " * max(
        1, width - sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text)
    )


def clean(x):
    return "".join(ch if ch.isprintable() else " " for ch in str(x))


def chunks(text, width):
    line = ""
    used = 0
    for ch in clean(text):
        size = (
            0 if unicodedata.combining(ch) else 2 if unicodedata.east_asian_width(ch) in "WF" else 1
        )
        if used + size > width:
            yield line
            line, used = "", 0
        line += ch
        used += size
    yield line


class Menu:
    def __init__(self, win=None):
        self.win = win
        self.positions = {}
        self.lang = "en"
        if win:
            import curses

            curses.set_escdelay(45)
            try:
                curses.curs_set(0)
            except curses.error:
                pass

    def t(self, key, *args):
        return tr(self.lang, key, *args)

    def key(self):
        import curses as c

        ch = self.win.get_wch()
        if ch == "\x04":
            raise EOFError
        if ch == "\x1b":
            # SSH clients may send CSI arrows in application keypad mode.
            self.win.timeout(45)
            try:
                following = self.win.get_wch()
                if following in ("[", "O"):
                    tail = self.win.get_wch()
                    if tail in ("A", "B"):
                        return "up" if tail == "A" else "down"
                    if tail == "2":
                        for _ in range(3):
                            self.win.get_wch()
                        return ""
            except c.error:
                pass
            finally:
                self.win.timeout(-1)
            return "esc"
        return {
            c.KEY_UP: "up",
            c.KEY_DOWN: "down",
            c.KEY_RESIZE: "resize",
            c.KEY_ENTER: "enter",
            "\n": "enter",
            "\r": "enter",
            c.KEY_BACKSPACE: "bs",
            "\x7f": "bs",
            "\b": "bs",
        }.get(ch, ch if isinstance(ch, str) else "")

    def size(self):
        h, w = self.win.getmaxyx()
        if h < 15 or w < 54:
            raise Plain
        return h, w - 4

    def draw(self, title, lines, footer, selected=-1):
        import curses as c

        h, w = self.size()
        self.win.erase()

        def row(y, x, style=0):
            value = clean(x)
            first = next(chunks(value, w))
            if first != value:
                first = next(chunks(value, w - 3)) + "..."
            try:
                self.win.addstr(y, 2, first, style)
            except c.error:
                pass

        row(1, title, c.A_BOLD)
        for i, line in enumerate(lines[: h - 6]):
            row(i + 3, line, c.A_REVERSE if i == selected else 0)
        row(h - 2, footer)
        self.win.refresh()

    def show(self, title, *lines):
        if not self.win:
            print(clean(title), *map(clean, lines), sep="\n")
            input(self.t("more") + " ")
            return
        pos = 0
        while True:
            h, w = self.size()
            rows = [s for line in lines for s in chunks(line, w)]
            pos = min(pos, max(0, len(rows) - (h - 6)))
            self.draw(title, rows[pos:], "↑↓  " + self.t("more"))
            k = self.key()
            if k in ("esc", "enter", "q"):
                return
            if k == "down":
                pos += 1
            if k == "up":
                pos = max(pos - 1, 0)

    def choose(
        self,
        title,
        choices,
        *,
        note="",
        search=False,
        default=None,
        hints=None,
        details=(),
        help_text="",
    ):
        """Rows are (stable value, displayed label). Never return a filtered-out row."""
        query = ""
        selected = self.positions.get(title) if default is None else default
        while True:
            rows = [
                (i, clean(label))
                for i, label in choices
                if query.casefold() in clean(label).casefold()
            ]
            idx = next((j for j, r in enumerate(rows) if r[0] == selected), 0)
            hint = hints.get(rows[idx][0], note) if rows and hints else note
            if search:
                hint = self.t("filter") + "  " + query if query else self.t("search")
            help_value = (
                help_text.get(rows[idx][0], hint)
                if isinstance(help_text, dict) and rows
                else help_text or hint
            )
            if not self.win:
                print("\n" + clean(title), *map(clean, details), sep="\n")
                for j, (_, label) in enumerate(rows, 1):
                    print(
                        ("> " if j - 1 == idx and default is not None else "  ") + f"{j}. {label}"
                    )
                if not rows:
                    print(self.t("no_match"))
                if hint:
                    print(clean(hint))
                answer = input(self.t("numbers") + " > ").strip()
                if answer.startswith("?"):
                    if isinstance(help_text, dict):
                        if (
                            len(answer) < 7
                            and answer[1:].isdecimal()
                            and 0 < int(answer[1:]) <= len(rows)
                        ):
                            help_value = help_text.get(rows[int(answer[1:]) - 1][0], hint)
                        else:
                            help_value = " / ".join(help_text.values())
                    self.show(self.t("details"), *details, help_value)
                    continue
                if answer in ("0", "\x1b"):
                    if query:
                        query = ""
                        continue
                    raise Back
                if answer == "q" and not query:
                    raise EOFError
                if search and answer.startswith("/"):
                    query = answer[1:]
                    continue
                if not answer and default is not None:
                    answer = str(idx + 1)
                if not (answer.isdecimal() and len(answer) < 7 and 1 <= int(answer) <= len(rows)):
                    continue
                idx = int(answer) - 1
            else:
                h, w = self.size()
                info = list(details[: h - 11])
                visible = h - 8 - len(info)
                start = max(0, idx - visible + 1)
                lines = [
                    ("> " if j == idx else "  ") + v
                    for j, (_, v) in enumerate(rows[start : start + visible], start)
                ]
                if not lines:
                    lines = [self.t("no_match")]
                lines += ["", hint]
                self.draw(
                    title, info + lines, self.t("keys"), idx - start + len(info) if rows else -1
                )
                k = self.key()
                if k == "esc":
                    if query:
                        query = ""
                        continue
                    raise Back
                if k == "q" and not search:
                    raise EOFError
                if k in ("up", "down") and rows:
                    selected = rows[(idx + (1 if k == "down" else -1)) % len(rows)][0]
                    continue
                if k == "?" and rows:
                    self.show(self.t("details"), *details, rows[idx][1], help_value)
                    continue
                if search and k == "bs":
                    query = query[:-1]
                    continue
                if search and len(k) == 1 and k.isprintable():
                    query += k
                    continue
                if k != "enter" or not rows:
                    continue
            selected = rows[idx][0]
            self.positions[title] = selected
            return selected

    def edit(self, title, initial="", *, secret=False, local=False):
        if not self.win:
            from getpass import getpass

            prompt = clean(title) + "   " + self.t("plain_keys")
            if initial:
                prompt += " [" + clean(initial) + "]"
            value = (getpass if secret else input)(prompt + " > ")
            if value in ("\x1b", "/back"):
                raise Back
            return value or initial
        text = initial
        while True:
            h, w = self.size()
            value = self.t("hidden") if secret else list(chunks("> " + text + "_", w))[-1]
            self.draw(title, [value, "", self.t("tab") if local else ""], self.t("edit_keys"))
            k = self.key()
            if k == "esc":
                raise Back
            if k == "enter":
                return text
            if k == "bs":
                text = text[:-1]
            elif k == "\x15":
                text = ""
            elif k == "\t" and local and text:
                import glob

                matches = glob.glob(glob.escape(os.path.expanduser(text)) + "*")
                if matches:
                    text = os.path.commonprefix(matches)
                    if len(matches) == 1 and os.path.isdir(text):
                        text += "/"
            elif len(k) == 1 and k.isprintable():
                text += k


def interact(callback):
    """Fallback never needs a terminal database or an optional dependency."""
    size = shutil.get_terminal_size()
    try:
        if (
            os.getenv("TERM", "dumb") not in ("", "dumb", "unknown")
            and size.columns >= 54
            and size.lines >= 15
        ):
            try:
                import curses
            except ImportError:
                pass
            else:
                try:
                    curses.setupterm()
                    if curses.tigetstr("kcuu1") and curses.tigetstr("kcud1"):
                        return curses.wrapper(lambda screen: callback(Menu(screen)))
                except Plain:
                    pass
                except curses.error:
                    if not os.isatty(0):
                        return
        return callback(Menu())
    except (Back, KeyboardInterrupt, EOFError):
        pass
