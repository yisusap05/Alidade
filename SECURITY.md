# Security

## Reporting a problem

If you think you have found a way to make Alidade do harm, please don't open a public issue. On this repository's page, go to **Security > Report a vulnerability**: only the maintainers can read it.

Tell us which version you have, what happens and how to repeat it. A sample file helps, as long as there is nothing private in it. You can write in any language.

This is a small project kept up in spare time, so an answer may take some days. You will get one, and credit for the finding if you want it.

## Which versions get fixes

Only the latest one. Alidade tells you when there is a new version, and installs it when you press the button.

## What matters most here

- A file that runs something, or writes outside its folder, just by being opened or converted.
- Anything that leaves the PC without being in [the list of when it goes online](README.md#when-it-goes-online).
- An engine or an update that is installed without matching its SHA-256.
- **Phone**: getting in without the code on the screen, or reaching files that weren't shared.
- Something that *Redact* or *No traces* says it has removed and can still be recovered.

Problems in LibreOffice, FFmpeg, Pandoc and the other engines are best reported to their own projects. If Alidade brings an old version of one of them with a known problem, do tell us.
