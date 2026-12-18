"""Durable serving index for operator-imported publisher video sitemap metadata.

No arbitrary URL fetching, scraping, playback resolution or provider credentials.
The importer consumes a local sitemap retrieved by a trusted, policy-compliant
crawler/operator. Publisher claims remain source-page metadata, not availability
or rights guarantees. This uses the existing PostgreSQL database, not new hosting.
"""
import argparse
import json
from datetime import datetime,timezone
import os
import re
import unicodedata
from pathlib import Path
import xml.etree.ElementTree as ET
from urllib.parse import urlsplit
from .video_search import public_url,document_page,row,identity,episode,tokens,_EPISODE,watch_page,specific_video_metadata,cjk_query_parts,suggestion_terms,season_intent,entity_terms,contextual_query,topic_query
from .video_query_expansion import concept_groups, spelling_tsquery, hashtag_groups

MAX_XML=10*1024*1024
MAX_ROWS=5000
NS={"s":"http://www.sitemaps.org/schemas/sitemap/0.9",
    "v":"http://www.google.com/schemas/sitemap-video/1.1"}


def parse_sitemap(raw,sitemap_url,*,on_video_hint=None):
    sitemap=public_url(sitemap_url)
    if not sitemap or not isinstance(raw,bytes) or len(raw)>MAX_XML:
        raise ValueError("invalid publisher sitemap")
    # Reject UTF-16 and other alternate XML encodings as well as DTD/entity
    # declarations; this importer accepts bounded UTF-8 XML only.
    decoded=raw.decode("utf-8-sig")
    if "\x00" in decoded or "<!DOCTYPE" in decoded.upper() or "<!ENTITY" in decoded.upper():
        raise ValueError("unsupported XML")
    root=ET.fromstring(decoded)
    if root.tag!="{"+NS["s"]+"}urlset":
        raise ValueError("expected publisher video URL set")
    host=urlsplit(sitemap).hostname
    documents={}
    for node in root.findall("s:url",NS):
        raw_watch=node.findtext("s:loc",default="",namespaces=NS)
        watch=public_url(raw_watch)
        if not watch or urlsplit(watch).hostname!=host:
            continue
        conventional=watch_page(watch)
        if not conventional and on_video_hint is None:
            continue
        videos=node.findall("v:video",NS)
        # Primary-purpose conservative admission: a single video per URL.
        if len(videos)!=1: continue
        v=videos[0]
        def field(name): return (v.findtext("v:"+name,default="",namespaces=NS) or "").strip()
        if not (public_url(field("content_loc")) or public_url(field("player_loc"))):
            continue
        if field("family_friendly").lower()=="no": continue
        # The current schema cannot represent regional/device/subscription
        # eligibility or expiration. Do not index records with these flags
        # until the serving layer can enforce them.
        if any(v.find("v:"+name,NS) is not None for name in
               ("restriction","platform","expiration_date")): continue
        if field("requires_subscription").lower()=="yes": continue
        thumb=public_url(field("thumbnail_loc"))
        if not thumb: continue
        candidate=row(field("title"),watch,thumbnail=thumb,duration=field("duration"),
            published=field("publication_date"),provider="Mobster Index")
        if not candidate: continue
        if not conventional:
            # A publisher can use any path for a video. A nonstandard URL
            # must pass live validation before a document can be created.
            if raw_watch==watch and specific_video_metadata(candidate["title"],watch,thumb):
                on_video_hint(watch,candidate["title"])
            continue
        date=None
        if candidate["published_at"]:
            try:
                date=datetime.fromisoformat(candidate["published_at"].replace("Z","+00:00"))
                if date.tzinfo is None: date=date.replace(tzinfo=timezone.utc)
            except ValueError: date=None
        pair=episode(candidate["title"]) or (None,None)
        key=identity(watch)
        if len(key)>2048: continue
        documents[key]=(key,watch,sitemap,host,candidate["title"],thumb,
            int(candidate["duration"]) if candidate["duration"] else None,date,*pair)
        if len(documents)>MAX_ROWS: raise ValueError("sitemap exceeds import row limit")
    return list(documents.values())


def parse_publisher_catalogue(raw):
    """Trusted operator-reviewed publisher metadata, not a public ingestion API.

    The legacy publisher_sitemap column stores the actual publisher source
    URL, which may be a sitemap or an official reviewed video catalogue.
    Do not import arbitrary provider/user claims through this entry point.
    """
    if not isinstance(raw,bytes) or len(raw)>MAX_XML:
        raise ValueError("invalid catalogue")
    payload=json.loads(raw)
    if not isinstance(payload,dict) or set(payload)!={"publisherSource","records"}:
        raise ValueError("invalid catalogue shape")
    source=public_url(payload["publisherSource"])
    records=payload["records"]
    if not source or not isinstance(records,list) or len(records)>MAX_ROWS:
        raise ValueError("invalid catalogue source or size")
    host=urlsplit(source).hostname
    documents={}
    for record in records:
        if not isinstance(record,dict) or set(record)!={"url","title","thumbnail","duration","publishedAt"}:
            raise ValueError("invalid reviewed video record")
        url=public_url(record["url"])
        thumbnail=public_url(record["thumbnail"])
        # Reviewed video catalogues may identify individual entries by a
        # details path plus a video-specific preview. Never treat /details/
        # as watch evidence on the open web or grant public admission here.
        details = bool(url and thumbnail and url == record["url"]
                       and not urlsplit(url).query
                       and re.fullmatch(r"/details/[A-Za-z0-9_-]{1,180}",urlsplit(url).path)
                       and urlsplit(thumbnail).path.startswith("/video/"))
        if not url or urlsplit(url).hostname!=host or not (watch_page(url) or details):
            raise ValueError("record is not a same-publisher watch page")
        candidate=row(record["title"],url,thumbnail=thumbnail,duration=record["duration"],
            published=record["publishedAt"],provider="Mobster Index")
        if not candidate or not thumbnail:
            raise ValueError("invalid video metadata")
        date=None
        if candidate["published_at"]:
            date=datetime.fromisoformat(candidate["published_at"].replace("Z","+00:00"))
            if date.tzinfo is None: date=date.replace(tzinfo=timezone.utc)
        pair=episode(candidate["title"]) or (None,None)
        key=identity(url)
        if len(key)>2048: raise ValueError("canonical identity too long")
        documents[key]=(key,url,source,host,candidate["title"],thumbnail,
            int(candidate["duration"]) if candidate["duration"] else None,date,*pair)
    return list(documents.values())


def import_documents(connection,documents):
    if not isinstance(documents,list) or len(documents)>MAX_ROWS:
        raise ValueError("invalid import batch")
    with connection.cursor() as cur:
        cur.executemany("""INSERT INTO mobster_video_search_document
            (canonical_key,watch_url,publisher_sitemap,domain,title,thumbnail_url,
             duration_seconds,published_at,season_number,episode_number)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT(canonical_key) DO UPDATE SET
              watch_url=excluded.watch_url,publisher_sitemap=excluded.publisher_sitemap,
              domain=excluded.domain,title=excluded.title,thumbnail_url=excluded.thumbnail_url,
              duration_seconds=excluded.duration_seconds,published_at=excluded.published_at,
              season_number=excluded.season_number,episode_number=excluded.episode_number,
              observed_at=now(),video_description=NULL
            WHERE mobster_video_search_document.domain=excluded.domain
              AND mobster_video_search_document.admission_kind='legacy'""",documents)
    return len(documents)


def retrieval_source(*,safe_only=False,public_index=False):
    if public_index:
        return "mobster_public_video_search_document"
    return "mobster_general_video_search_document" if safe_only else "mobster_video_search_document"


def search_index(connection,query,page,count,*,safe_only=False,public_index=False,suggestions=False):
    if type(page) is not int or not 0<=page<=100 or type(count) is not int or not 1<=count<=20:
        raise ValueError("invalid index page")
    requested_season=season_intent(query)
    terms=entity_terms(query) if requested_season is not None else tokens(query if suggestions else topic_query(query))
    if not terms: return [],False
    term=" ".join(terms[:24])
    season,number=episode(query) or (None,None)
    groups = concept_groups(terms[:24]) if requested_season is None else ()
    alternatives = any(len(group)>1 for group in groups)
    normalized=unicodedata.normalize("NFKC",query).casefold().strip()
    cjk_parts,other_parts=cjk_query_parts(query) if requested_season is None else ([],[])
    cjk=bool(cjk_parts)
    source=retrieval_source(safe_only=safe_only,public_index=public_index)
    prefix=suggestion_terms(query) if suggestions else None
    spelling=spelling_tsquery(terms) if requested_season is None and not cjk and not suggestions else ''
    # The stored vector uses PostgreSQL's parser on the original title.
    # Python-split dates or HTML entities can create nonexistent lexemes.
    # Preserve a bounded raw-parser alternative alongside normalized recall.
    raw_query=query[:300]
    with connection.cursor() as cur:
        if prefix:
            # All tokens are restricted ASCII alphanumerics by suggestion_terms.
            # Bind the tsquery; only the final term can be a prefix.
            expression=" & ".join([*prefix[:-1],prefix[-1]+":*"])
            cur.execute(f"""SELECT title,watch_url,thumbnail_url,duration_seconds,published_at
                FROM {source}
                WHERE admission_kind='primary_watch'
                  AND observed_at >= now()-interval '30 days'
                  AND title_tokens @@ to_tsquery('simple',%s)
                ORDER BY (title_tokens @@ plainto_tsquery('simple',%s)) DESC,
                    ts_rank_cd(title_tokens,to_tsquery('simple',%s)) DESC,
                    published_at DESC NULLS LAST,canonical_key
                LIMIT %s OFFSET %s""",(expression,term,expression,count+1,page*count))
        elif cjk:
            # GIN character intersection narrows the candidate pool; exact
            # contiguous substring checks eliminate character-order false hits.
            # Bound query length and retain the same strict freshness gate.
            checks=" AND ".join("strpos(normalize(title,NFKC),%s)>0" for _ in cjk_parts)
            chars=sorted(set("".join(cjk_parts)))
            other_check=" AND title_tokens @@ plainto_tsquery('simple',%s)" if other_parts else ""
            other_params=(" ".join(other_parts),) if other_parts else ()
            cur.execute(f"""SELECT title,watch_url,thumbnail_url,duration_seconds,published_at
                FROM {source}
                WHERE admission_kind='primary_watch'
                  AND observed_at >= now()-interval '30 days'
                  AND regexp_split_to_array(normalize(title,NFKC),'') @> %s::text[]
                  AND """+checks+other_check+"""
                ORDER BY (normalize(title,NFKC)=%s) DESC,
                    published_at DESC NULLS LAST,canonical_key
                LIMIT %s OFFSET %s""",(chars,*cjk_parts,*other_params,normalized,count+1,page*count))
        elif requested_season is not None and season is None:
            # Known episode rows carry a normalized season_number. Keep
            # season-only titles with NULL metadata for the strict ranker.
            cur.execute(f"""SELECT title,watch_url,thumbnail_url,duration_seconds,published_at
                FROM {source}
                WHERE admission_kind='primary_watch'
                  AND observed_at >= now()-interval '30 days'
                  AND title_tokens @@ plainto_tsquery('simple',%s)
                  AND (season_number=%s OR season_number IS NULL)
                ORDER BY (season_number=%s) DESC NULLS LAST,
                    ts_rank_cd(title_tokens,plainto_tsquery('simple',%s)) DESC,
                    published_at DESC NULLS LAST,canonical_key
                LIMIT %s OFFSET %s""",(term,requested_season,requested_season,term,count+1,page*count))
        elif public_index and not suggestions and contextual_query(query):
            # One candidate set and one pagination contract: complete title
            # matches and existing spelling/alias recall precede context-only
            # matches. Context uses the bounded publisher description, not body.
            conditions = " && ".join(
                "(" + " || ".join("plainto_tsquery('simple',%s)" for _ in group) + ")"
                for group in groups)
            alias_params = tuple(word for group in groups for word in group)
            fuzzy = " OR title_tokens @@ to_tsquery('simple',%s)" if spelling else ""
            fuzzy_params = (spelling,) if spelling else ()
            title_match = ("(title_tokens @@ ("+conditions+")"+fuzzy+
                " OR title_tokens @@ plainto_tsquery('simple',%s))")
            # The same indexed title vector can match exact joined hashtag
            # lexemes. The ranker verifies the # boundary and all concepts.
            tag_clause=''
            tag_params=()
            tags=hashtag_groups(terms)
            if tags:
                expr=" && ".join(
                    "("+" || ".join("plainto_tsquery('simple',%s)" for _ in (*aliases,*joined))+")"
                    for aliases,joined in zip(groups,tags))
                tag_clause=f" OR (strpos(title,'#')>0 AND title_tokens @@ ({expr}))"
                tag_params=tuple(w for aliases,joined in zip(groups,tags) for w in (*aliases,*joined))
            # Keep this expression identical to the migration's GIN expression.
            context_vector = "(title_tokens || to_tsvector('simple'::regconfig,coalesce(video_description,'')))"
            cur.execute(f"""SELECT title,watch_url,thumbnail_url,duration_seconds,published_at,video_description
                FROM {source}
                WHERE admission_kind='primary_watch'
                  AND observed_at >= now()-interval '30 days'
                  AND ({title_match}{tag_clause}
                       OR (video_description IS NOT NULL AND
                           ({context_vector} @@ plainto_tsquery('simple',%s)
                            OR {context_vector} @@ ({conditions}))))
                ORDER BY {title_match} DESC,
                    (lower(normalize(title,NFKC))=%s) DESC,
                    (title_tokens @@ plainto_tsquery('simple',%s)) DESC,
                    (title_tokens @@ ({conditions})) DESC,
                    (title_tokens @@ phraseto_tsquery('simple',%s)) DESC,
                    ts_rank_cd(title_tokens,plainto_tsquery('simple',%s)) DESC,
                    ts_rank_cd({context_vector},plainto_tsquery('simple',%s)) DESC,
                    published_at DESC NULLS LAST,canonical_key
                LIMIT %s OFFSET %s""",(*alias_params,*fuzzy_params,raw_query,*tag_params,term,*alias_params,
                    *alias_params,*fuzzy_params,raw_query,normalized,term,*alias_params,
                    term,term,term,count+1,page*count))
        elif alternatives or spelling:
            # Complete concept matches precede one-edit recall, before paging.
            # All user-derived text is bound, including the ASCII tsquery.
            conditions = " && ".join(
                "(" + " || ".join("plainto_tsquery('simple',%s)" for _ in group) + ")"
                for group in groups)
            alias_params = tuple(word for group in groups for word in group)
            fuzzy_condition = " OR title_tokens @@ to_tsquery('simple',%s)" if spelling else ""
            fuzzy_params = (spelling,) if spelling else ()
            cur.execute(f"""SELECT title,watch_url,thumbnail_url,duration_seconds,published_at
                FROM {source}
                WHERE admission_kind='primary_watch'
                  AND observed_at >= now()-interval '30 days'
                  AND (title_tokens @@ ("""+conditions+")"+fuzzy_condition+"""
                       OR title_tokens @@ plainto_tsquery('simple',%s))
                ORDER BY (title_tokens @@ plainto_tsquery('simple',%s)) DESC,
                    (title_tokens @@ ("""+conditions+""")) DESC,
                    (lower(normalize(title,NFKC))=%s) DESC,
                    (title_tokens @@ phraseto_tsquery('simple',%s)) DESC,
                    ts_rank_cd(title_tokens,plainto_tsquery('simple',%s)) DESC,
                    published_at DESC NULLS LAST,canonical_key
                LIMIT %s OFFSET %s""",(*alias_params,*fuzzy_params,raw_query,term,*alias_params,
                                       normalized,term,term,count+1,page*count))
        elif season is None:
            # Apply the strongest lexical intent signals across the eligible
            # corpus before LIMIT/OFFSET, not just within each returned page.
            cur.execute(f"""SELECT title,watch_url,thumbnail_url,duration_seconds,published_at
                FROM {source}
                WHERE admission_kind='primary_watch'
                  AND observed_at >= now()-interval '30 days'
                  AND (title_tokens @@ plainto_tsquery('simple',%s)
                       OR title_tokens @@ plainto_tsquery('simple',%s))
                ORDER BY (lower(normalize(title,NFKC))=%s) DESC,
                    (title_tokens @@ phraseto_tsquery('simple',%s)) DESC,
                    ts_rank_cd(title_tokens,plainto_tsquery('simple',%s)) DESC,
                    published_at DESC NULLS LAST,canonical_key
                LIMIT %s OFFSET %s""",(term,raw_query,normalized,term,term,count+1,page*count))
        else:
            cur.execute(f"""SELECT title,watch_url,thumbnail_url,duration_seconds,published_at
            FROM {source}
            WHERE admission_kind='primary_watch'
              AND title_tokens @@ plainto_tsquery('simple',%s)
              AND observed_at >= now()-interval '30 days'
              AND (%s::integer IS NULL OR season_number IS NULL
                   OR (season_number=%s AND episode_number=%s))
            ORDER BY CASE WHEN season_number=%s AND episode_number=%s THEN 0 ELSE 1 END,
               ts_rank_cd(title_tokens,plainto_tsquery('simple',%s)) DESC,
               published_at DESC NULLS LAST,canonical_key
            LIMIT %s OFFSET %s""",(term,season,season,number,season,number,term,count+1,page*count))
        records=cur.fetchall()
    out=[]
    for record in records[:count]:
        title,url,thumb,duration,date=record[:5]
        item=row(title,url,thumbnail=thumb,duration=duration,
            published=date.isoformat() if date else None,provider="Mobster Index")
        if item and specific_video_metadata(item['title'],item['url'],item['thumbnail_url']):
            if len(record)==6 and isinstance(record[5],str) and record[5]:
                item["_publisher_description"]=record[5]
            out.append(item)
    return out,len(records)>count


def main():
    parser=argparse.ArgumentParser(description="Import a locally acquired publisher video sitemap")
    parser.add_argument("sitemap_file",type=Path)
    parser.add_argument("--publisher-sitemap-url")
    parser.add_argument("--publisher-catalogue",action="store_true",help="Import reviewed official watch-page metadata JSON")
    parser.add_argument("--apply",action="store_true",help="Write to the explicitly selected DATABASE_URL")
    args=parser.parse_args()
    if args.publisher_catalogue == bool(args.publisher_sitemap_url):
        parser.error("select exactly one of --publisher-catalogue or --publisher-sitemap-url")
    with args.sitemap_file.open("rb") as f:
        raw=f.read(MAX_XML+1)
    docs=parse_publisher_catalogue(raw) if args.publisher_catalogue else parse_sitemap(raw,args.publisher_sitemap_url)
    if not args.apply:
        print("Eligible metadata records:",len(docs),"(dry run; no writes)")
        return
    import psycopg
    with psycopg.connect(os.environ["DATABASE_URL"]) as db:
        count=import_documents(db,docs)
    print("Processed metadata records:",count)

if __name__=="__main__":
    main()
