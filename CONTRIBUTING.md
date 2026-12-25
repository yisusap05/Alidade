# Helping with Alidade

Thank you for being here. You don't need to write code to help.

- **Something fails.** Open **Help** at the top of the window and report it from there: the form comes filled in, and you read it before sending it. Or [open an issue](https://github.com/yisusap05/Alidade/issues/new/choose).
- **A format is missing.** Ask for it with the [format request](https://github.com/yisusap05/Alidade/issues/new?template=format_request.yml). The ones people ask for go first.
- **A security problem.** Please don't open an issue. [Tell us in private](SECURITY.md).

You can write in any language.

## Changing the code

You need Windows and Python 3.14 or later to run every test.

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
python main.py
python -m unittest discover -s tests -t .
```

The tests that need LibreOffice, Pandoc, FFmpeg, AutoCAD or 7-Zip are skipped if you don't have them.

For anything larger than a small fix, open an issue first, so that nobody works for nothing.

What we care about:

- **Files stay on the PC.** Nothing new may go online. A test fails if a new file starts to.
- **The original file is never changed.**
- **No new dependencies** unless there is no other way: everybody downloads them.
- **A test for each change**, with sample files made by the test itself. Never add somebody's real file.
- **Simple words** on the screen, in English. When something fails, say what to do about it.

GitHub runs the tests on every pull request, builds the installer and tries it on two versions of Windows.

By sending a change you agree to publish it under the project's [GPL-3.0 license](LICENSE).
