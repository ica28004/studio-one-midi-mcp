# Studio One 6.6.4 Artist WinMM MCP Server (`studio-one-midi`)

Windows 11 x64 上の **PreSonus Studio One 6.6.4 Artist** を、Google Antigravity・Claude Code・Claude Desktop などの MCP クライアントから安全に制御するためのローカル `stdio` MCP サーバー（v0.3.0 / 3層構成・21ツール）です。

> **Windows 専用です。** 作者の環境(Windows 11 24H2 + Studio One 6.6.4 Artist)でだけ動作を確かめています。ほかの版で動くかは分かりません。
>
> 使うのも直すのも、自己責任でお願いします。**試す前に、曲(`.song`)のコピーを取ってください。** サポートの約束はできませんが、MIT ライセンスなので、自由に直して使えます。

## 特徴とセキュリティ設計

- **Windows 標準 `winmm.dll` を `ctypes` で直接呼び出し**: `python-rtmidi` や `mido` などの C++ 拡張ビルド依存を持ちません。
- **公式 Python MCP SDK (`mcp==2.3.0`)・`stdio` 専用**: HTTP/OAuth ポートを開かず、依存関係は [uv.lock](uv.lock) でバージョン固定（`uv add --no-build` で wheel のみ導入）しています。
- **2 ポート同時保持（MCU + Control Link）**: `S1_MCP_MIDI_PORT`（`S1-MCP`）と `S1_MCP_CL_PORT`（`S1-CL`）を別ポートで同時に保持し、再生・ミキサー操作と任意コマンド・マクロ起動を干渉なく併用できます。
- **内蔵音源への誤爆防止**: `Microsoft GS Wavetable Synth` への接続は既定で拒否します（`allow_unsafe_synth=True` 明示時のみ許可）。
- **遅延接続**: 起動時にポートが見つからなくてもプロセスを落とさず、環境変数設定時または `s1_connect` 呼び出し時に接続します。

## 構成ファイル

| パス | 役割 |
|---|---|
| [run_s1_mcp.py](run_s1_mcp.py) | `stdio` MCP サーバー起動エントリポイント |
| [src/s1_mcp/midi_backend.py](src/s1_mcp/midi_backend.py) | `MidiBackend` 抽象クラス・64-bit `WinMMBackend`（出力＋MIDIループバック検査） |
| [src/s1_mcp/mcu.py](src/s1_mcp/mcu.py) | Mackie Control Universal (MCU / `F1..F8`)・Control Link MIDI コマンド生成 |
| [src/s1_mcp/bridge.py](src/s1_mcp/bridge.py) | 第2層: Studio One JS Bridge メールボックスクライアント（Note 119 ドアベル） |
| [src/s1_mcp/bridge_installer.py](src/s1_mcp/bridge_installer.py) | 第2層 User Device / EditTasks の安全プランナー・インストーラ（[scripts/setup_bridge.py](scripts/setup_bridge.py)） |
| [src/s1_mcp/song_layer.py](src/s1_mcp/song_layer.py) | 第3層: `studio-one-file` を使った非破壊 `.song` 検査・編集ラッパー |
| [src/s1_mcp/self_check.py](src/s1_mcp/self_check.py) | 自己チェック: WAV 音響解析・純 Python PNG 生成・Studio One ウィンドウ検査/キャプチャ |
| [src/s1_mcp/server.py](src/s1_mcp/server.py) | 公式 `mcp` v2 `MCPServer` 実装（3層統合・21 ツール） |
| [tests/](tests/) | 単体テスト・2 ポート結合テスト・第2/3層・自己チェック・実サブプロセス `stdio` 結合テスト |
| [.agents/mcp_config.example.json](.agents/mcp_config.example.json) | Google Antigravity 用 MCP 設定テンプレート |

## 入れ方

[uv](https://docs.astral.sh/uv/) が要ります。

```powershell
git clone https://github.com/ica28004/studio-one-midi-mcp.git
cd studio-one-midi-mcp
uv sync
```

曲ファイルの編集(第3層)と、Studio One の中で動く橋渡し(第2層)は、ほかの方が公開している道具を使います。使う人だけ、別に取ってきてください。作者が試した版に固定しています。

```powershell
git clone https://github.com/halkawasemi/studio-one-file.git _oss_ref/studio-one-file
git -C _oss_ref/studio-one-file checkout 1f524a3
git clone https://github.com/NeanderthalMan/studio-one-mcp.git _oss_ref/studio-one-mcp
git -C _oss_ref/studio-one-mcp checkout 378e27e
```

この先の例では、置いた場所を `C:/tools/studio-one-midi-mcp` としています。自分の場所に読み替えてください。

## 事前セットアップ（Windows 11 24H2 + Studio One 6.6.4 Artist）

1. **仮想 MIDI ポートの作成（`S1-MCP` と `S1-CL`）**
   - `loopMIDI`（または Windows 11 25H2 以降であれば Windows MIDI Services）で **`S1-MCP`** と **`S1-CL`** の 2 本を作成します。
   - **重要（Win11 24H2 実測知見）**: `loopMIDI` に新しいポートを後から追加した直後は OS 側のループバック配線が反映されず送信が空振りすることがあります。追加後にタスクトレイアイコンを右クリックして **`Exit`** で終了し、`loopMIDI` を再起動してください。
2. **Studio One 側の設定（外部デバイスは 1 ポート 1 デバイス）**
   - `Studio One > オプション > 外部デバイス > 追加` から以下 2 つを登録し、**`送信先` は必ず `なし`** にします（ループ防止）。
     1. **`Mackie > Control`**: `受信元 = S1-MCP` / `送信先 = なし`
     2. **`新規コントロールサーフェス`**（任意名 `S1-CL`）: `受信元 = S1-CL` / `送信先 = なし`
3. **Control Link（`S1-CL`）へのコマンド・マクロ割り当て手順**
   - ミキサー（`F3`）左端の **`外部`** → **`S1-CL`** を開き、**`MIDI Learn` を青（ON）** にした状態で `s1_send_cc` 等を送ってノブを出現させます。
   - **`MIDI Learn` が ON の間**にノブの `CC` ラベル付近を **左クリック** して **`ボタン（押す/離す）`** または **`ボタン（オン/オフ）`** に変更します（ノブのメニューはこの左クリック操作で開きます）。
   - **`MIDI Learn` を OFF（グレー）** に戻してから、ボタンを **右クリック** → **`コマンドを割り当て...`** でコマンドまたは自作マクロを割り当てます。
   - **使い分け**: `ボタン（押す/離す）` には `s1_trigger_control_link(..., mode="pulse")`（`127 → 0`）、`ボタン（オン/オフ）` には `mode="on"` / `"off"` を使います。

## MCP クライアント接続例

### Google Antigravity

グローバル設定 `~/.gemini/config/mcp_config.json` に登録すると、`Plugins > Installed > MCP Servers` 一覧にも表示されます。設定テンプレートは [.agents/mcp_config.example.json](.agents/mcp_config.example.json) にあります。

```json
{
  "mcpServers": {
    "studio-one-midi": {
      "command": "C:/tools/studio-one-midi-mcp/.venv/Scripts/python.exe",
      "args": ["C:/tools/studio-one-midi-mcp/run_s1_mcp.py"],
      "cwd": "C:/tools/studio-one-midi-mcp",
      "env": {
        "S1_MCP_MIDI_PORT": "S1-MCP",
        "S1_MCP_CL_PORT": "S1-CL"
      }
    }
  }
}
```

### Claude Desktop / Claude Code

同じ JSON の `"studio-one-midi"` ブロックを各クライアントの `mcpServers` 設定へ貼り付けて利用できます。

## 提供ツール（21 種）

### 第1層: 仮想 MIDI（MCU / Control Link・11 種）

| ツール名 | 主な引数 | 内容 |
|---|---|---|
| `s1_list_midi_ports` | なし | Windows の MIDI 出力・入力ポート一覧と `mcu` / `control_link` 接続状態を返す |
| `s1_connect` | `port_name`, `target`, `allow_unsafe_synth` | `target`（`"mcu"` / `"control_link"`）ごとに仮想 MIDI 出力ポートへ接続 |
| `s1_disconnect` | `target` | `"all"` / `"mcu"` / `"control_link"` の MIDI 出力ポートを閉じる |
| `s1_transport` | `action` | `play` / `stop` / `record` / `cycle` / `rewind` / `fast_forward` / `save` / `undo` / `redo` |
| `s1_set_fader` | `strip`, `level` | チャンネル `1..8` または `"master"` のフェーダーを `0..100%`（14-bit Pitch Bend）に設定 |
| `s1_strip_button` | `strip`, `action` | チャンネル `1..8` の `mute` / `solo` / `rec_arm` / `select` をトグル |
| `s1_pan` | `strip`, `delta` | チャンネル `1..8` の MCU V-Pot 相対パン移動（`-63..+63`） |
| `s1_bank` | `direction` | `bank_left` / `bank_right` / `channel_left` / `channel_right` |
| `s1_function_key` | `key` | MCU ファンクションキー `F1..F8`（`key=1..8`, Note `54..61`）を押下 |
| `s1_send_cc` | `cc`, `value`, `channel` | Control Link ポート（未設定時は MCU ポート）へ任意 MIDI CC（`0..127`）を送信 |
| `s1_trigger_control_link` | `cc`, `channel`, `mode` | Control Link へ `mode="pulse"`（`127→0`）／`"on"`（`127`）／`"off"`（`0`）を送信 |

### 第2層: 双方向 Studio One JS Bridge（3 種）

> 事前配置用 CLI: `C:\tools\studio-one-midi-mcp\.venv\Scripts\python.exe C:\tools\studio-one-midi-mcp\scripts\setup_bridge.py --dry-run`（配置時は `--install`）

| ツール名 | 主な引数 | 内容 |
|---|---|---|
| `s1_bridge_status` | なし | メールボックス `status.json` を確認し、Studio One 側ブリッジのロード状態を返す |
| `s1_bridge_call` | `op`, `args`, `timeout_sec` | `ping` / `song` / `channels` / `tracks` / `editNotes` 等を呼び出す |
| `s1_live_inspect` | `timeout_sec` | `ping`・`song`・`transport`・`channels`・`meters` を一括読み取り |

### 第3層: 非破壊オフライン `.song` 編集（4 種）

| ツール名 | 主な引数 | 内容 |
|---|---|---|
| `s1_song_inspect` | `path` | `.song` のトラック・パフォーマンス・ミキサーを読み取り専用で確認 |
| `s1_song_set_mixer` | `source`, `dest`, `settings`, `dry_run` | 新規 `.song` コピーへゲイン/パン変更を書き出し CRC32 検証 |
| `s1_song_import_midi` | `source`, `dest`, `midi_path`, `track_map`, `mode` | `.mid` ファイルを新規 `.song` コピーへ取り込み CRC32 検証 |
| `s1_song_edit_notes` | `source`, `dest`, `performance`, `operations` | ノート/CC 編集を新規 `.song` コピーへ適用し CRC32 検証 |

### 自己チェック診断（3 種）

| ツール名 | 主な引数 | 内容 |
|---|---|---|
| `s1_self_check_midi` | `port_name`, `timeout_sec` | WinMM MIDI In/Out ループバックで実送信・到達・遅延(ms)を検証 |
| `s1_analyze_wav` | `path`, `reference_path` | WAV の無音・ピーク/RMS dBFS・クリップ検出・参照 WAV 比較を実施 |
| `s1_inspect_window` | `capture_path` | Studio One ウィンドウの起動・座標確認と任意 PNG キャプチャ |

## テストと実機確認記録

```powershell
C:\tools\studio-one-midi-mcp\.venv\Scripts\python.exe -m unittest discover -s C:\tools\studio-one-midi-mcp\tests -v
```

- **実機で確かめたこと（Studio One 6.6.4 Artist / Windows 11 24H2）**:
  - **Mackie Control (`S1-MCP`)**: `play` / `stop`（再生音確認）、`cycle`・Ch1 `mute` / `solo`・Ch1 フェーダー（30% → 75%）・Ch1 パン（±20）の動作を確認。
  - **Control Link (`S1-CL`)**: `MIDI Learn` で `Control1 (CC 20)` に `トランスポート > スタート` を割り当て、`S1-CL` 送信で再生開始 → 2秒後に `S1-MCP` の `stop` で停止することを確認。

## ライセンスと参考にした OSS

このリポジトリは MIT ライセンスです([LICENSE](LICENSE))。設計の参考にした OSS(いずれも MIT。リポジトリには同梱していません):

- [NeanderthalMan/studio-one-mcp](https://github.com/NeanderthalMan/studio-one-mcp) — `bridge_installer.py` は、利用者が別途取得したこのリポジトリの `device/` を Studio One へ配置します
- [b4blue/fender-studio-mcp](https://github.com/b4blue/fender-studio-mcp)
- [tiwadara/StudioOneMcp](https://github.com/tiwadara/StudioOneMcp)
- [halkawasemi/studio-one-file](https://github.com/halkawasemi/studio-one-file)

Studio One は PreSonus(Fender)の商標です。本ソフトは非公式で、PreSonus とは関係ありません。

## 作者

GitHub: [ica28004](https://github.com/ica28004) / サイト: [oikko.com](https://oikko.com)(AI と手作りの道具・動画の記録)
