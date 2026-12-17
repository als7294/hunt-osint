"""GHunt local patch (scripts/ghunt_patch.py selftest): Workspace accounts no longer crash the People parser or Maps."""
import runpy

runpy.run_path("scripts/ghunt_patch.py", run_name="ghunt_patch")["_selftest"]()
