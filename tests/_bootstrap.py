"""テスト実行用の sys.path 準備 (ローカル開発用)。

パッケージをインストールせずに `python -m unittest discover -s tests`
で回せるよう、本リポジトリの src と、兄弟リポジトリ
aegis-lib-core-py / aegis-lib-wolfx-py / aegis-lib-foreign-py の
src を sys.path へ足すだけの小物。各テストモジュールの先頭で
`import _bootstrap` する。
(配布時は pyproject の依存どおり aegis-lib-core / aegis-lib-wolfx /
aegis-lib-foreign を導入すること)
"""

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
for _src in (
    _ROOT / "src",
    _ROOT.parent / "aegis-lib-core-py" / "src",
    _ROOT.parent / "aegis-lib-wolfx-py" / "src",
    _ROOT.parent / "aegis-lib-foreign-py" / "src",
):
    if str(_src) not in sys.path:
        sys.path.insert(0, str(_src))
