"""The file actions a run takes, and what stands in front of them.

Handlers: `read` (read_file), `write` (write_file, edit_file), `fsops` (delete, move, mkdir) and
`mediaops` (view_image). Path gates they share: `seals` (what no run may touch) and `grounding`
(what must have been looked at first). Content gates on a write: `fileformat` and `recipeprose`.
Behind a read: `readwindow` (the page returned) and `docread` (a document as Markdown). `phases`
notes what a file action says about the run's phase; `mediafallback` turns attached images into
text for a model that cannot see them.
"""
