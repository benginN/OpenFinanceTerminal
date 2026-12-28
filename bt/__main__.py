import os
import sys

if sys.version_info < (3, 9):
    sys.exit("Python 3.9 ya da yenisi gerekli.")
if not __package__:                    # python3 /klasör/bt mcp: başka klasörden başlatan istemci paketin yerini böyle bulur
    sys.path[0] = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if sys.argv[1:2] == ["mcp"]:
    from bt.mcp import main as mcp

    sys.exit(mcp(sys.argv[2:]))
from bt.server.main import main

sys.exit(main())
