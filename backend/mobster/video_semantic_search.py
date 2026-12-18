"""Optional local pretrained multilingual E5 recall. Disabled by default.

Model files and inference runtime must be provisioned explicitly. No remote
inference, automatic downloads, query logging or persistent query embeddings.
"""
import argparse
import math
import os
from pathlib import Path
import re
import threading
from .video_search import episode, row, specific_video_metadata

DIM=384
MAX_BATCH=32


def literal(values):
    vector=[float(v) for v in values]
    if len(vector)!=DIM or not all(math.isfinite(v) for v in vector):
        raise ValueError("invalid semantic vector")
    norm=math.sqrt(sum(v*v for v in vector))
    if not 0.99<=norm<=1.01:
        raise ValueError("semantic vector must be normalized")
    return "["+",".join(format(v,".8g") for v in vector)+"]"


class LocalE5:
    def __init__(self,path,revision):
        self.path=Path(path).resolve()
        if not re.fullmatch(r"[0-9a-f]{40}",revision or ""):
            raise ValueError("explicit model revision required")
        self.model_id="multilingual-e5-small:"+revision
        self._model=None
        self._lock=threading.Lock()

    def encode(self,texts,*,query=False):
        if not 1<=len(texts)<=MAX_BATCH or any(not isinstance(t,str) or not 1<=len(t)<=512 for t in texts):
            raise ValueError("invalid semantic inputs")
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("semantic encoder busy")
        try:
            if self._model is None:
                if not self.path.is_dir():
                    raise RuntimeError("local model unavailable")
                from sentence_transformers import SentenceTransformer
                self._model=SentenceTransformer(str(self.path),device="cpu",
                      local_files_only=True,trust_remote_code=False)
                if self._model.get_sentence_embedding_dimension()!=DIM:
                    self._model=None
                    raise ValueError("unexpected model dimension")
                self._model.max_seq_length=128
            prefix="query: " if query else "passage: "
            vectors=self._model.encode([prefix+t for t in texts],
                batch_size=min(len(texts),8),normalize_embeddings=True,
                show_progress_bar=False)
            return [literal(v) for v in vectors]
        finally:
            self._lock.release()


def make_encoder(path,revision):
    backend=os.environ.get("MOBSTER_E5_BACKEND","sentence-transformers")
    if backend=="onnx":
        from .video_e5_onnx import OnnxE5
        return OnnxE5(path,revision,os.environ["MOBSTER_E5_MODEL_SHA256"],
                      os.environ["MOBSTER_E5_TOKENIZER_SHA256"],
                      int(os.environ.get("MOBSTER_E5_CPU_THREADS","1")))
    if backend!="sentence-transformers": raise ValueError("unknown semantic backend")
    return LocalE5(path,revision)


def configured():
    # No implicit model loading during application startup.
    if os.environ.get("MOBSTER_SEMANTIC_SEARCH_ENABLED","false").lower()!="true":
        return None
    encoder=make_encoder(os.environ["MOBSTER_E5_LOCAL_PATH"],os.environ["MOBSTER_E5_REVISION"])
    threshold=float(os.environ["MOBSTER_E5_MIN_SIMILARITY"])
    if not 0.0<threshold<1.0:
        raise ValueError("explicit calibrated similarity threshold required")
    return encoder,threshold


def passage(title,description):
    """Use bounded publisher context, preserving the title and old title-only input."""
    if not isinstance(title,str) or not 1<=len(title)<=512:
        raise ValueError("invalid semantic title")
    if not description:
        return title
    if not isinstance(description,str) or len(description.encode("utf-8"))>1024:
        raise ValueError("invalid semantic description")
    # Both existing encoders accept at most 512 characters and truncate
    # token sequences at 128. Title comes first, not page body or user data.
    return (title+"\n"+description)[:512]


def refresh_batch(connection,encoder,*,limit=16,after_key=None,public_index=False):
    if type(limit) is not int or not 1<=limit<=MAX_BATCH:
        raise ValueError("invalid batch size")
    from .video_index import retrieval_source
    source = retrieval_source(public_index=public_index)
    with connection.cursor() as cur:
        cur.execute(f"""SELECT d.canonical_key,d.title,d.video_description FROM {source} d
            LEFT JOIN mobster_video_semantic_v1 v ON v.canonical_key=d.canonical_key
            WHERE d.admission_kind='primary_watch' AND d.observed_at>=now()-interval '30 days'
              AND (%s::text IS NULL OR d.canonical_key>%s)
              AND (v.canonical_key IS NULL OR v.source_title<>d.title OR v.model_id<>%s
                   OR v.source_description IS DISTINCT FROM d.video_description)
            ORDER BY d.canonical_key LIMIT %s""",(after_key,after_key,encoder.model_id,limit))
        records=cur.fetchall()
        vectors=encoder.encode([passage(title,description) for _,title,description in records]) if records else []
        if len(vectors)!=len(records): raise ValueError("embedding batch mismatch")
        written=0
        for (key,title,description),vector in zip(records,vectors):
            cur.execute(f"""INSERT INTO mobster_video_semantic_v1(canonical_key,source_title,source_description,model_id,embedding)
                SELECT canonical_key,title,video_description,%s,%s::vector FROM {source}
                WHERE canonical_key=%s AND title=%s AND video_description IS NOT DISTINCT FROM %s
                  AND admission_kind='primary_watch'
                  AND observed_at>=now()-interval '30 days'
                ON CONFLICT(canonical_key) DO UPDATE SET source_title=excluded.source_title,
                source_description=excluded.source_description,model_id=excluded.model_id,embedding=excluded.embedding,indexed_at=now()""",
                (encoder.model_id,vector,key,title,description))
            written+=max(0,cur.rowcount)
    return {"scanned":len(records),"written":written,
            "next_after_key":records[-1][0] if len(records)==limit else None}


def refresh_public(connect, encoder):
    """One small batch across all dispatchers, after observation commits."""
    with connect() as db:
        db.execute("SET LOCAL statement_timeout='2s'")
        db.execute("SET LOCAL lock_timeout='100ms'")
        if not db.execute("""SELECT pg_try_advisory_xact_lock(
                hashtext('mobster:public-video-embeddings:v1')::bigint)""").fetchone()[0]:
            return None
        return refresh_batch(db, encoder, limit=8, public_index=True)


def recall(connection,encoder,threshold,query,page,count,*,safe_only=False,public_index=False):
    if not 0.0<threshold<1.0 or not 0<=page<=100 or not 1<=count<=20:
        raise ValueError("invalid semantic bounds")
    # Exact episodes, identifiers/numbers and very short queries stay lexical.
    if episode(query) or any(ch.isdigit() for ch in query) or len(query.strip())<3:
        return [],False
    vector=encoder.encode([query],query=True)[0]
    from .video_index import retrieval_source
    source=retrieval_source(safe_only=safe_only,public_index=public_index)
    with connection.cursor() as cur:
        cur.execute(f"""SELECT d.title,d.watch_url,d.thumbnail_url,d.duration_seconds,d.published_at,
                1-(v.embedding <=> %s::vector) AS similarity,d.video_description
            FROM mobster_video_semantic_v1 v JOIN {source} d
              ON d.canonical_key=v.canonical_key
            WHERE v.model_id=%s AND v.source_title=d.title
              AND v.source_description IS NOT DISTINCT FROM d.video_description
              AND d.admission_kind='primary_watch'
              AND d.observed_at>=now()-interval '30 days'
              AND (v.embedding <=> %s::vector)<=%s
            ORDER BY v.embedding <=> %s::vector,d.canonical_key
            LIMIT %s OFFSET %s""",(vector,encoder.model_id,vector,1-threshold,vector,count+1,page*count))
        records=cur.fetchall()
    output=[]
    for title,url,thumb,duration,date,score,description in records[:count]:
        if not math.isfinite(float(score)) or float(score)<threshold: continue
        candidate=row(title,url,thumbnail=thumb,duration=duration,
                      published=date.isoformat() if date else None,provider="Mobster Index")
        if candidate and candidate["thumbnail_url"] and specific_video_metadata(title,url,thumb):
            if description:
                candidate["_publisher_description"]=description
            output.append(candidate)
    return output,len(records)>count


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--model",required=True)
    p.add_argument("--revision",required=True)
    p.add_argument("--batches",type=int,default=1)
    p.add_argument("--apply",action="store_true")
    p.add_argument("--batch-size",type=int,default=8)
    p.add_argument("--max-seconds",type=int,default=120)
    p.add_argument("--probe",action="store_true",help="Measure local model without database access")
    args=p.parse_args()
    import time
    import json
    if not 1<=args.batch_size<=MAX_BATCH or not 1<=args.max_seconds<=3600:
        p.error("invalid batch/time budget")
    if args.probe and args.apply: p.error("probe must not write")
    if not args.probe and (not args.apply or not 1<=args.batches<=100):
        p.error("explicit --apply and 1..100 batches required; use rehearsal database only")
    encoder=make_encoder(args.model,args.revision)
    if args.probe:
        import resource
        started=time.monotonic()
        encoder.encode(["butter chicken"],query=True)
        cold=time.monotonic()-started
        started=time.monotonic()
        vectors=encoder.encode(["バターチキンカレー","football highlights"])
        query=encoder.encode(["butter chicken"],query=True)[0]
        q=json.loads(query)
        similarities=[sum(a*b for a,b in zip(q,json.loads(v))) for v in vectors]
        print(json.dumps({"cold_seconds":cold,"warm_probe_seconds":time.monotonic()-started,
                          "max_rss_platform_units":resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                          "similarities":similarities,"database_applied":False}))
        return
    import psycopg
    after=None
    started=time.monotonic()
    for _ in range(args.batches):
        if time.monotonic()-started>=args.max_seconds: break
        with psycopg.connect(os.environ["DATABASE_URL"],connect_timeout=5) as db:
            result=refresh_batch(db,encoder,after_key=after,limit=args.batch_size)
        print(json.dumps(result),flush=True)
        after=result["next_after_key"]
        if after is None: break


if __name__=="__main__":
    main()
