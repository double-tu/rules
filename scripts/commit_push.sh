#!/usr/bin/env bash
# 提交产物并推送。用法: scripts/commit_push.sh "<提交信息>" [build.py 参数...]
#
# 两个 workflow 都可能被同一次 push 触发而并行跑，后推的那一方会遇到
# "cannot lock ref 'refs/heads/main'"。这里失败即拉取远端、重建产物、amend 后重试。
set -uo pipefail

MSG="$1"; shift

git config user.name  "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
git add dist sources/auto data STATUS.md
if git diff --cached --quiet; then echo "无变更"; exit 0; fi
git commit -q -m "$MSG"

for i in 1 2 3; do
  if git push -q; then echo "推送成功"; exit 0; fi
  echo "推送失败（第 $i 次），拉取远端后重建产物再试"
  git fetch -q origin main
  # 冲突一律保留远端已推送版本，随后用本地 sources 重新生成
  git rebase -X theirs origin/main >/dev/null 2>&1 || git rebase --abort || true
  python scripts/build.py "$@" >/dev/null
  python scripts/status.py >/dev/null
  git add -A
  git commit -q --amend --no-edit
  sleep 15
done

echo "推送失败：已重试 3 次" >&2
exit 1
