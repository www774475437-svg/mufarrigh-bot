#!/usr/bin/env bash
# يحفظ ملف الحالة الصغير (state.json) في فرع مستقل اسمه state، بالتزام واحد فقط يُستبدل كل مرة.
# الملف لا يحوي أي صوت ولا أي نص تفريغ: المشرف، قائمة المسموح لهم، الحد اليومي، وعدّاد اليوم.
set -euo pipefail
STATE_PATH="${STATE_PATH:-$RUNNER_TEMP/state.json}"

case "${1:-}" in
  load)
    if git fetch -q --depth=1 origin state 2>/dev/null; then
      git show FETCH_HEAD:state.json > "$STATE_PATH"
    else
      echo '{}' > "$STATE_PATH"
    fi
    sha256sum "$STATE_PATH" | cut -d' ' -f1 > "$STATE_PATH.sum"
    ;;
  save)
    [ -f "$STATE_PATH" ] || exit 0
    new=$(sha256sum "$STATE_PATH" | cut -d' ' -f1)
    old=$(cat "$STATE_PATH.sum" 2>/dev/null || true)
    [ "$new" = "$old" ] && exit 0
    export GIT_AUTHOR_NAME="$GIT_NAME" GIT_AUTHOR_EMAIL="$GIT_EMAIL"
    export GIT_COMMITTER_NAME="$GIT_NAME" GIT_COMMITTER_EMAIL="$GIT_EMAIL"
    blob=$(git hash-object -w "$STATE_PATH")
    tree=$(printf '100644 blob %s\tstate.json\n' "$blob" | git mktree)
    commit=$(git commit-tree "$tree" -m "state")
    git push -q -f origin "$commit:refs/heads/state"
    echo "$new" > "$STATE_PATH.sum"
    ;;
  *)
    echo "usage: state.sh load|save"; exit 1 ;;
esac
