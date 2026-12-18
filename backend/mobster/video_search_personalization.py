"""Opt-in account ranking using the shared server recommendation engine.

Only already ranked strict video results enter here. Never infer native
creator relationships from external publisher display names.
"""
from datetime import date
from collections import Counter
from .video_search import tokens, diversify
from .video_query_expansion import topic_concept

from .recommendation import engine
from .recommendation.service import adapt_profile

VIDEO_SURFACES={"home","shorts","topic","creator","search","live"}


def _upload_date(value):
    if not isinstance(value,str):
        return ""
    try:
        return date.fromisoformat(value[:10]).strftime("%Y%m%d")
    except ValueError:
        return ""


def _multilingual_topics(value):
    if not isinstance(value,str):
        return set()
    keys=set()
    for token in tokens(value[:512])[:48]:
        concept=topic_concept(token)
        if concept:
            keys.add("topic:"+concept)
        elif not token.isascii() and not token.isdigit():
            keys.add("word:"+token)
    return keys


def _history_interests(profile,query):
    """Read only the existing account-scoped, opted-in search history.

    No synthetic events, model retraining, extra writes or history disclosure.
    Ignore concepts already present in the active query: these belong to
    relevance rather than the tie-breaking interest signal.
    """
    history=profile.get("searched_queries")
    if not isinstance(history,(list,tuple)):
        return {}
    active=_multilingual_topics(query)
    counts=Counter()
    for value in history[:30]:
        counts.update(_multilingual_topics(value)-active)
    return {key:min(3,count) for key,count in counts.items()}


def _history_tiebreak(ordered,query,profile):
    interests=_history_interests(profile,query)
    strength=max(0.0,min(1.0,engine._safe_float(profile.get("personalization_strength"),0.65)))
    if not interests or not strength:
        return sorted(ordered,key=lambda row:-row["relevance_tier"])
    # Preserve explicit negative interests and the shared model's ordering.
    # A positive history match can move at most two model-ranking positions
    # inside its query-relevance tier. No extra candidates are admitted.
    negatives=set()
    for key in ("disliked_titles","skipped_titles"):
        values=profile.get(key) or []
        if isinstance(values,(list,tuple)):
            for value in values[:100]:
                negatives.update(_multilingual_topics(value))
    for event in profile.get("feedback_events",[])[-100:]:
        if event.get("type") in {"dislike","not_interested"}:
            negatives.update(_multilingual_topics(event.get("title")))
    def key(pair):
        position,row=pair
        topics=_multilingual_topics(row["title"])
        bonus=0 if topics & negatives else min(2.0,
            sum(interests.get(topic,0) for topic in topics)*strength)
        return (-row["relevance_tier"],position-bonus,position)
    return [row for _,row in sorted(enumerate(ordered),key=key)]


def rerank(rows, query, profile, catalogue):
    trusted = adapt_profile(profile,catalogue)
    if engine._safe_float(trusted.get("personalization_strength"),0.65)<=0:
        return list(rows)
    for key in ("followed_creators","followed_creator_ids","followed_creator_keys","creator_affinity"):
        trusted.pop(key,None)
    # Transfer only hydrated native video feedback into the search scoring
    # context. These copies never become persisted search interactions.
    trusted["feedback_events"]=[
        dict(event,surface="search",creator="",creator_id="")
        for event in trusted.get("feedback_events",[])
        if event.get("media_type")=="video" and event.get("surface") in VIDEO_SURFACES
    ]
    trusted["active_query"] = query[:100]
    # Use a distinct identity namespace; native blocks are not external IDs.
    originals = {"indexed-video:"+row["video_id"]:row for row in rows}
    prepared = [{"url":key,"title":row["title"],"uploader":"",
                 "platform":"Mobster Index","media_type":"video",
                 "thumbnail":row.get("thumbnail_url"),
                 "upload_date":_upload_date(row.get("published_at")),
                 "duration":engine._safe_int(row.get("duration"))}
                for key,row in originals.items()]
    ranked = engine.rank_candidates(prepared,trusted,surface="search")
    ordered = []
    seen = set()
    for candidate in ranked:
        key = candidate.get("url")
        if key in originals and key not in seen:
            ordered.append(originals[key])
            seen.add(key)
    ordered.extend(row for key,row in originals.items() if key not in seen)
    # Personalization can only break ties in query relevance. The original
    # candidate set and pagination are unchanged even if the model filters.
    return diversify(_history_tiebreak(ordered,query,trusted))
