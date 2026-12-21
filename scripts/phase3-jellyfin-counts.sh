#!/usr/bin/env bash
set -a; source ~/services/ripper/.env; set +a
for collapse in true false; do
  echo "CollapseBoxSetItems=$collapse"
  curl -s -H "Authorization: MediaBrowser Token=\"$JELLYFIN_API_KEY\"" \
    "$JELLYFIN_URL/Items?ParentId=f137a2dd21bbc1b99aa5c0f6bf02a805&IncludeItemTypes=Movie&Recursive=true&CollapseBoxSetItems=$collapse&Limit=0" \
    | python3 -c "import json,sys; print(json.load(sys.stdin).get('TotalRecordCount'))"
done
echo "Search Cars:"
curl -s -H "Authorization: MediaBrowser Token=\"$JELLYFIN_API_KEY\"" \
  "$JELLYFIN_URL/Items?SearchTerm=Cars&IncludeItemTypes=Movie&Recursive=true&CollapseBoxSetItems=false&Fields=Path" \
  | python3 -c "import json,sys; [print(i['Name'], i.get('ProductionYear'), i.get('Path')) for i in json.load(sys.stdin).get('Items',[])]"
