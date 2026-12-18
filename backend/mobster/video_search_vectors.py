"""Optional lexical-vector recall for Mobster's own strict watch-page index.

The shared encoder is a hashed title encoder, NOT a pretrained semantic
model. Vector candidates remain subject to the existing query relevance gate.
No external model service, user profile or private query vector is persisted.
"""
from .recommendation.vector_index import encode_title, vector_literal
from .video_search import episode, row, relevance, specific_video_metadata

MAX_BATCH=200
MAX_PAGE=100


def refresh_batch(connection, *, limit=100, after_key=None):
    if type(limit) is not int or not 1<=limit<=MAX_BATCH:
        raise ValueError("invalid vector batch")
    if after_key is not None and (not isinstance(after_key,str) or not 1<=len(after_key)<=2048):
        raise ValueError("invalid vector checkpoint")
    with connection.cursor() as cur:
        cur.execute("""SELECT d.canonical_key,d.title
            FROM mobster_video_search_document d
            LEFT JOIN mobster_video_search_vector_v1 v ON v.canonical_key=d.canonical_key
            WHERE d.admission_kind='primary_watch'
              AND d.observed_at>=now()-interval '30 days'
              AND (%s::text IS NULL OR d.canonical_key>%s)
              AND (v.canonical_key IS NULL OR v.source_title<>d.title)
            ORDER BY d.canonical_key LIMIT %s""",(after_key,after_key,limit))
        records=cur.fetchall()
        written=0
        for key,title in records:
            vector=encode_title(title)
            if vector is None:
                continue
            cur.execute("""INSERT INTO mobster_video_search_vector_v1(canonical_key,source_title,embedding)
                SELECT canonical_key,title,%s::vector FROM mobster_video_search_document
                WHERE canonical_key=%s AND title=%s AND admission_kind='primary_watch'
                  AND observed_at>=now()-interval '30 days'
                ON CONFLICT(canonical_key) DO UPDATE SET source_title=excluded.source_title,
                  embedding=excluded.embedding,indexed_at=now()""",(vector_literal(vector),key,title))
            written+=max(0,cur.rowcount)
    return {"scanned":len(records),"written":written,
            "next_after_key":records[-1][0] if len(records)==limit else None}


def prune_batch(connection, *, limit=100):
    if type(limit) is not int or not 1<=limit<=MAX_BATCH:
        raise ValueError("invalid vector batch")
    with connection.cursor() as cur:
        cur.execute("""DELETE FROM mobster_video_search_vector_v1 v WHERE v.canonical_key IN (
            SELECT stale.canonical_key FROM mobster_video_search_vector_v1 stale
            WHERE NOT EXISTS (
                SELECT 1 FROM mobster_video_search_document d
                WHERE d.canonical_key=stale.canonical_key AND d.title=stale.source_title
                  AND d.admission_kind='primary_watch' AND d.observed_at>=now()-interval '30 days'
            ) ORDER BY stale.canonical_key LIMIT %s)""",(limit,))
        return max(0,cur.rowcount)


def recall(connection,query,page,count,*,safe_only=False,public_index=False):
    if type(page) is not int or not 0<=page<=MAX_PAGE or type(count) is not int or not 1<=count<=20:
        raise ValueError("invalid vector page")
    # Approximate retrieval is inappropriate for exact episode requests.
    if episode(query):
        return [],False
    vector=encode_title(query)
    if vector is None:
        return [],False
    from .video_index import retrieval_source
    source=retrieval_source(safe_only=safe_only,public_index=public_index)
    with connection.cursor() as cur:
        cur.execute(f"""SELECT d.title,d.watch_url,d.thumbnail_url,d.duration_seconds,d.published_at
            FROM mobster_video_search_vector_v1 v
            JOIN {source} d ON d.canonical_key=v.canonical_key
            WHERE d.admission_kind='primary_watch' AND d.title=v.source_title
              AND d.observed_at>=now()-interval '30 days'
            ORDER BY v.embedding <=> %s::vector
            LIMIT %s OFFSET %s""",(vector_literal(vector),count+1,page*count))
        records=cur.fetchall()
    output=[]
    for title,url,thumb,duration,date in records[:count]:
        candidate=row(title,url,thumbnail=thumb,duration=duration,
                      published=date.isoformat() if date else None,provider="Mobster Index")
        if candidate and specific_video_metadata(candidate['title'],candidate['url'],candidate['thumbnail_url']) and relevance(query,candidate) is not None:
            output.append(candidate)
    return output,len(records)>count
