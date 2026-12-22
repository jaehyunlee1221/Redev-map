#!/usr/bin/env bash
# data/raw(건축물대장·실거래 등) 보관: GitHub 릴리스 'data-raw'에 압축 파일로. Actions 캐시는 7일 안 쓰면 지워져서 대신 씀
#   store.sh restore | save | save-state(구역 변화 비교 기준)   (GH_TOKEN 필요)
set -euo pipefail
TAG=data-raw; ok=$HOME/.store-restored
names() { gh release view $TAG --json assets --jq ".assets[].name | select(startswith(\"$1-\"))" | sort; }
case "$1" in
restore)
  rm -f "$ok" "$ok-nostate"
  if ! gh api "repos/$GITHUB_REPOSITORY/releases?per_page=100" --jq '.[].tag_name' > /tmp/tags; then echo "릴리스 목록 조회 실패"; exit 1; fi
  if ! grep -qx $TAG /tmp/tags; then echo "보관본 없음 → 처음부터 수집"; touch "$ok"; exit 0; fi
  f=$(names raw | tail -1)
  if [ -z "$f" ]; then echo "보관본 없음 → 처음부터 수집"; touch "$ok"; exit 0; fi
  for i in 1 2 3; do gh release download $TAG -p "$f" -O /tmp/raw.tar.zst --clobber && break; [ $i = 3 ] && exit 1; sleep 10; done
  mkdir -p data && tar --zstd -xf /tmp/raw.tar.zst -C data && rm /tmp/raw.tar.zst
  s=$(names state | tail -1)
  if [ -n "$s" ]; then gh release download $TAG -p "$s" -O data/raw/state.json --clobber || { echo "비교 기준을 못 받음 → 이번엔 갱신 안 함"; touch "$ok-nostate"; }; fi
  touch "$ok"; echo "보관본 복원: $f ($(du -sh data/raw | cut -f1))" ;;
save)
  [ -f "$ok" ] || { echo "복원에 실패한 실행 → 보관본을 덮어쓰지 않음"; exit 0; }
  [ -d data/raw ] || exit 0
  f=raw-$(date -u +%Y%m%d%H%M%S).tar.zst
  tar --zstd -cf "/tmp/$f" -C data raw
  gh release view $TAG >/dev/null 2>&1 || gh release create $TAG --latest=false --title '수집 데이터 보관' --notes '건축물대장·실거래 등 공공데이터 원본. 파이프라인이 자동으로 갱신 (지우면 처음부터 다시 받음)'
  gh release upload $TAG "/tmp/$f"                       # 새 파일이 다 올라간 뒤에
  names raw | head -n -2 | while read -r o; do gh release delete-asset $TAG "$o" -y; done   # 최근 2개만 남김
  echo "보관 완료: $f ($(du -h "/tmp/$f" | cut -f1))" ;;
save-state)
  { [ -f "$ok" ] && [ ! -f "$ok-nostate" ] && [ -f data/raw/state.json ]; } || exit 0
  f=state-$(date -u +%Y%m%d%H%M%S).json
  cp data/raw/state.json "/tmp/$f" && gh release upload $TAG "/tmp/$f"
  names state | head -n -2 | while read -r o; do gh release delete-asset $TAG "$o" -y; done
  echo "비교 기준 저장: $f" ;;
esac
