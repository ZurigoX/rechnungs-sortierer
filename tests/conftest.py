import os, tempfile
# Tests duerfen nie die echte Datenbank/Einstellungen beruehren
os.environ["RS_DATA_DIR"] = tempfile.mkdtemp(prefix="rs_test_")
