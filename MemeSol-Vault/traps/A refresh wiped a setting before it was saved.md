# Trap — a refresh wiped a setting before it was saved

**Cost:** a setting that looked changed and was not. Joedson set the GMGN
safety stop from 70 to 0, scrolled to the save button, and found 70 again.

The dashboard refreshes every eight seconds, and `renderSettings()` rebuilt
the whole form from the server's values each time - over whatever had been
typed and not saved yet. Anything slower than eight seconds between typing
and clicking save was lost, silently.

**Memetic had the same bug first, and fixed it.** The fix never came across,
because the two dashboards are separate code. A fact about how a page like
this behaves transfers between the projects even when a trading verdict does
not ([[Advice from the sibling project does not transfer]]).

**The fix (#101), the same as Memetic's, and both halves are needed:**

- the form is not rebuilt while it is in use - a field in focus, a change not
  yet saved, or a keystroke in the last four seconds;
- every field saves itself - on leaving it, and after a short pause while
  typing (so "10" is never saved as "1" on the way).

Checked in the browser: typed 0, sat through a refresh with the field in
focus, left it - the server had 0.

**The general shape:** a page that redraws itself on a timer must never
redraw what a person is holding.
