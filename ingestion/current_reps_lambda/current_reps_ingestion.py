"""AWS Lambda version of the current-members ingestion (see ../current_reps_ingestion.py).

Writes one full record per current member of Congress (Congress.gov plus Bioguide data) to
the DynamoDB table named in the event. Set CONGRESS_API_KEY in the Lambda's environment.

Example event: ``{"table": "Curr_Reps", "congress": 119, "total": 0}``
"""
import os
import re
import json
import datetime as dt
import requests
import boto3
from decimal import Decimal

# --- CONFIGURATION & CONSTANTS ---
API_ROOT = "https://api.congress.gov/v3"
# It is best practice to store this in Lambda Environment Variables
API_KEY = os.environ.get("CONGRESS_API_KEY", "")
HEADERS = {"X-Api-Key": API_KEY, "Accept": "application/json"}

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36")
HEADERS_BASE = {
    "User-Agent": UA,
    "Accept-Language": "en-US,en;q=0.9",
    "Cache-Control": "no-cache",
    "Pragma": "no-cache",
}

# Initialize global session for connection reuse across Lambda "warm starts"
sess = requests.Session()
sess.headers.update(HEADERS_BASE)

# --- HELPER FUNCTIONS ---

def to_dynamo(val):
    """Recursively convert floats to Decimal so the value can be written to DynamoDB."""
    if isinstance(val, dict):
        return {k: to_dynamo(v) for k, v in val.items()}
    if isinstance(val, list):
        return [to_dynamo(v) for v in val]
    if isinstance(val, float):
        return Decimal(str(val))
    return val

def now_et_string():
    """Return the current time in US Eastern time as a timestamp string (used for updateDate)."""
    # Fallback logic for timezones in Lambda environment
    try:
        from zoneinfo import ZoneInfo
        et = ZoneInfo("America/New_York")
    except Exception:
        try:
            from dateutil.tz import gettz
            et = gettz("America/New_York")
        except Exception:
            et = dt.timezone(dt.timedelta(hours=-5))
    d = dt.datetime.now(et)
    return f"{d:%Y-%m-%d} - {d:%H:%M:%S} ET"

def extract_members(payload: dict):
    """Return the list of members from a Congress.gov /member response, whichever key holds it."""
    if not isinstance(payload, dict):
        return []
    if isinstance(payload.get("members"), list):
        return payload["members"]
    data = payload.get("data") or {}
    if isinstance(data.get("members"), list):
        return data["members"]
    return []

def list_members(congress: int, limit: int = 250, current_only: bool = True, sess=None):
    """Page through the members of one Congress from the Congress.gov API.

    Args:
        congress: Congress number, e.g. 119.
        limit: Page size (at most 250).
        current_only: Only current members (``currentMember=true``).
        sess: Shared requests session.

    Yields:
        One member summary dict at a time.
    """
    s = sess or requests.Session()
    offset = 0
    limit = max(1, min(limit, 250))
    url = f"{API_ROOT}/member/congress/{congress}"
    while True:
        params = {"limit": limit, "offset": offset, "format": "json"}
        if current_only:
            params["currentMember"] = "true"
        r = s.get(url, headers=HEADERS, params=params, timeout=30)
        r.raise_for_status()
        data = r.json()
        members = extract_members(data)
        if not members:
            break
        for m in members:
            yield m
        if len(members) < limit:
            break
        offset += limit

def get_member_detail(bioguide_id: str, sess: requests.Session) -> dict:
    """Fetch one member's full record from the Congress.gov API.

    Args:
        bioguide_id: Bioguide id, e.g. ``"K000367"``.
        sess: Shared requests session.

    Returns:
        The JSON response, or {} if the member is not found.
    """
    url = f"{API_ROOT}/member/{bioguide_id}"
    r = sess.get(url, headers=HEADERS, params={"format": "json"}, timeout=30)
    if r.status_code == 404:
        return {}
    r.raise_for_status()
    return r.json()

def fetch_bioguide_json(sess: requests.Session, bioguide_id: str) -> dict:
    """Fetch a member's Bioguide JSON record (birth date, biography) from bioguide.congress.gov.

    Args:
        sess: Shared requests session.
        bioguide_id: Bioguide id.

    Returns:
        The record, or {} if it could not be fetched.
    """
    url = f"https://bioguide.congress.gov/search/bio/{bioguide_id}.json"
    try:
        r = sess.get(url, timeout=25, allow_redirects=True, headers={
            **HEADERS_BASE,
            "Accept": "application/json, text/plain, */*",
            "Referer": f"https://bioguide.congress.gov/search/bio/{bioguide_id}",
            "Origin": "https://bioguide.congress.gov",
        })
        ct = (r.headers.get("Content-Type") or "").lower()
        if r.status_code == 200 and "json" in ct:
            js = r.json()
            data = js.get("data") or {}
            return data if isinstance(data, dict) else {}
        else:
            print(f"[bioguide] {bioguide_id} status={r.status_code} ct={ct}")
    except Exception as e:
        print(f"[bioguide] {bioguide_id} error: {e}")
    return {}

def build_name_from_member(m: dict):
    """Build a display name from a member record's first, last and middle names."""
    first = (m.get("firstName") or m.get("givenName") or "").strip()
    last  = (m.get("lastName") or m.get("familyName") or "").strip()
    middle = (m.get("middleName") or m.get("middleInitial") or "").strip()
    display = (m.get("name") or m.get("displayName") or "").strip()
    parts = [p for p in [first, last, middle] if p]
    return " ".join(parts) if parts else (display or None)

def parse_terms_from_member(m: dict):
    """Turn a member's Congress.gov terms into a sorted list of {congress, chamber, district, state, party, start, departure} dicts.
    """
    terms_src = m.get("terms") or []
    terms = []
    for t in terms_src:
        if not isinstance(t, dict):
            continue
        congress = t.get("congress")
        chamber = t.get("chamber")
        if isinstance(chamber, str):
            c = chamber.lower()
            if "senate" in c: chamber = "Senate"
            elif "house" in c or "representative" in c: chamber = "House"
        
        def iso(prefix):
            """Build a YYYY-MM-DD date from the term's Year/Month/Day fields with the given prefix.
            """
            y, mo, d = t.get(prefix+"Year"), t.get(prefix+"Month"), t.get(prefix+"Day")
            try:
                if y and mo and d: return f"{int(y):04d}-{int(mo):02d}-{int(d):02d}"
                if y: return f"{int(y):04d}-01-01"
            except Exception:
                return None
            return None
            
        start = iso("start")
        end   = iso("end")
        state = t.get("stateCode") or t.get("stateAbbrev") or t.get("state")
        district = t.get("district") or t.get("regionType") or None
        terms.append({
            "congress": congress,
            "chamber": chamber,
            "district": district,
            "state": state,
            "party": None,
            "start": start,
            "departure": end,
        })
    terms = [x for x in terms if x.get("congress") or x.get("start") or x.get("departure")]
    terms.sort(key=lambda x: (x.get("start") or "0000-00-00", x.get("congress") or 0))
    ph = m.get("partyHistory") or []
    party_latest = None
    if isinstance(ph, list) and ph:
        pe = ph[-1]
        if isinstance(pe, dict):
            party_latest = pe.get("partyName") or pe.get("party")
    if party_latest:
        for t in terms:
            if not t.get("party"):
                t["party"] = party_latest
    return terms

def image_from_member(m: dict):
    """Return the member's official photo URL, or the Bioguide placeholder image."""
    placeholder = "https://bioguide.congress.gov/assets/placeholder_square.png"
    dep = m.get("depiction")
    if isinstance(dep, dict):
        img_url = dep.get("imageUrl") or dep.get("thumbnail")
        if img_url:
            return img_url
    return placeholder

def build_item(bioguide_id: str, cg_detail: dict, bg: dict) -> dict:
    """Assemble the DynamoDB record for one member.

    Args:
        bioguide_id: Bioguide id.
        cg_detail: Congress.gov member detail response.
        bg: Bioguide JSON record.

    Returns:
        Dict with bioguideId, image, name, birth, Bio, terms, updateDate and the Bioguide url.
    """
    m = cg_detail.get("member") or {}
    name = build_name_from_member(m)
    image = image_from_member(m)
    terms = parse_terms_from_member(m)
    birth = bg.get("birthDate") or m.get("birthDate") or None
    bio = bg.get("profileText") or bg.get("biographyText") or bg.get("profile")
    if not bio:
        b = m.get("biography")
        if isinstance(b, dict):
            bio = b.get("text") or b.get("content")
    return {
        "bioguideId": bioguide_id,
        "image": image,
        "name": name,
        "birth": birth,
        "Bio": bio,
        "terms": terms,
        "updateDate": now_et_string(),
        "url": f"https://bioguide.congress.gov/search/bio/{bioguide_id}",
    }

# --- MAIN LAMBDA HANDLER ---

def lambda_handler(event, context):
    """
    AWS Lambda Entry Point
    Sample Event: {"table": "Curr_Reps", "total": 10}
    """
    congress = event.get('congress', 119)
    table_name = event.get('table')
    region = event.get('region', 'us-east-2')
    limit = event.get('limit', 250)
    total_to_upsert = event.get('total', 545)

    if not table_name:
        return {
            'statusCode': 400,
            'body': json.dumps("Missing required parameter: 'table'")
        }

    # Initialize DynamoDB resource
    ddb = boto3.resource("dynamodb", region_name=region)
    table = ddb.Table(table_name)

    seen = set()
    total_count = 0

    try:
        with table.batch_writer() as writer:
            for m in list_members(congress, limit=limit, current_only=True, sess=sess):
                bioguide = (m.get("bioguideId") or m.get("bioguideID") or m.get("bioguide")) or ""
                if not bioguide:
                    ids = m.get("ids") or {}
                    bioguide = ids.get("bioguideId") or ids.get("bioguide") or ""
                
                if not bioguide or bioguide in seen:
                    continue

                cg_detail = get_member_detail(bioguide, sess) or {}
                bg = fetch_bioguide_json(sess, bioguide) or {}
                item = build_item(bioguide, cg_detail, bg)

                writer.put_item(Item=to_dynamo(item))
                seen.add(bioguide)
                total_count += 1
                
                # Logs will appear in CloudWatch
                print(f"Upserted {bioguide} (total={total_count})")

                if total_to_upsert and total_count >= total_to_upsert:
                    break

        result_msg = f"Success: wrote {total_count} members to {table_name}"
        print(result_msg)
        return {
            'statusCode': 200,
            'body': json.dumps(result_msg)
        }

    except Exception as e:
        error_msg = f"Error during ingestion: {str(e)}"
        print(error_msg)
        return {
            'statusCode': 500,
            'body': json.dumps(error_msg)
        }