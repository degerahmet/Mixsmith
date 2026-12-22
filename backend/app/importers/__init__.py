"""Reading existing music projects: stereo mixes, stems, and DAW project files.

Every importer turns its file into the same ``SourceProject`` (see ``model``). The rest is
shared: finding audio files (``assets``), working out what each Mixsmith track becomes
(``plan``), and rendering clips into one aligned stem (``stems``).

Nothing here runs content from a project. Plugins are read as names and settings only.
"""
