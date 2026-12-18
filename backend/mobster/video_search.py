"""Video-only retrieval and query-first ranking. No document search fallback.

The Rust index owns indexed watch-page metadata. Public provider APIs are
bounded supplemental retrieval lanes, not an assertion of global coverage.
Only source-page links are returned, never stream or download grants.
"""
import ipaddress
import hashlib
import json
import re
import threading
import unicodedata
from concurrent.futures import ThreadPoolExecutor, wait
from itertools import combinations
from urllib.parse import urlencode, urlsplit, urlunsplit, parse_qsl, unquote
from urllib.request import Request

from .video_provider_discovery import normalize_video
from .video_query_expansion import expanded_match, spelling_match, topic_concept, hashtag_groups, concept_groups

PEERTUBE = "https://sepiasearch.org/api/v1/search/videos"
ARCHIVE = "https://archive.org/advancedsearch.php"
MAX_BYTES = 1024 * 1024
_POOL = ThreadPoolExecutor(max_workers=6, thread_name_prefix="mobster-video-search")
_SLOTS = threading.BoundedSemaphore(6)
_EPISODE = re.compile(r"\b(?:s(?:eason|eries)?\s*0*(\d{1,3})\s*[-:,. ]*e(?:p(?:isode)?)?\s*0*(\d{1,3}))\b",re.I)
_SEASON = re.compile(r"\b(?:season|series|s)\s*0*(\d{1,3})\b",re.I)
_STOP = {"watch","online","full","video","the","a","an","on","in","of","and","free"}
_DOCUMENT_HOSTS = ("wikipedia.org","wikimedia.org","blogspot.com","wordpress.com","reddit.com","quora.com","medium.com")
_DOCUMENT_PATH = re.compile(r"/(?:wiki|blogs?|articles?|forums?|reviews?|news|posts|threads)(?:/|$)",re.I)
# A bare "player" segment can identify an athlete or account rather than media.
# Require an item after a video-shaped segment, not a collection landing page.
_WATCH_PATH = re.compile(r"/(?:watch(?:-online)?|videos?|episodes?|on-demand|shorts|reels?)/[^/]+",re.I)

def watch_page(url):
    """Conservative URL-shape evidence; never sufficient without video metadata."""
    if not url or document_page(url):
        return False
    p=urlsplit(url)
    path=unquote(p.path)
    if _WATCH_PATH.search(path):
        return True
    host=p.hostname or ""
    # Archive item URLs are a known metadata hint, not proof of a movie.
    if host=="archive.org" and re.fullmatch(r"/details/[^/]+/?",path):
        return True
    if host in {"youtube.com","www.youtube.com","m.youtube.com"} and path=="/watch":
        # The queue's canonicalization layer still validates the complete query.
        return any(k=="v" and re.fullmatch(r"[A-Za-z0-9_-]{11}",v)
                   for k,v in parse_qsl(p.query,keep_blank_values=True))
    if host=="youtu.be":
        return bool(re.fullmatch(r"/[A-Za-z0-9_-]{11}/?",path))
    if host in {"vimeo.com","www.vimeo.com"}:
        return bool(re.fullmatch(r"/[0-9]{1,20}/?",path))
    return False



def public_url(value):
    if not isinstance(value,str) or not 1<=len(value)<=2048 or any(c.isspace() or ord(c)<32 or c=="\\" for c in value):
        return None
    try:
        p=urlsplit(value); host=p.hostname or ""
        if p.scheme!="https" or p.username is not None or p.password is not None or p.port not in (None,443) or "." not in host or not re.fullmatch(r"[a-z0-9.-]+",host):
            return None
        if host.endswith((".local",".internal",".localhost",".test",".invalid",".lan",".onion",".")):
            return None
        try:
            ipaddress.ip_address(host)
            return None
        except ValueError:
            pass
        if not re.search(r"[a-z]",host.rsplit(".",1)[-1]):
            return None
        return urlunsplit(p._replace(fragment=""))
    except ValueError:
        return None


def document_page(url):
    p=urlsplit(url); host=p.hostname or ""
    return any(host==d or host.endswith("."+d) for d in _DOCUMENT_HOSTS) or bool(_DOCUMENT_PATH.search(unquote(p.path)))


def duration_seconds(value):
    if type(value) is int:
        return value if 0<value<=864000 else 0
    if not isinstance(value,str):
        return 0
    if value.isdigit():
        return duration_seconds(int(value)) if len(value)<=6 else 0
    m=re.fullmatch(r"PT(?:(\d{1,4})H)?(?:(\d{1,4})M)?(?:(\d{1,4})S)?",value,re.I)
    if m:
        h,mi,s=(int(v or 0) for v in m.groups())
        return duration_seconds(h*3600+mi*60+s)
    m=re.fullmatch(r"(\d{1,4}):(\d{2})(?::(\d{2}))?",value)
    if m:
        a,b,c=m.groups()
        return duration_seconds(int(a)*3600+int(b)*60+int(c) if c is not None else int(a)*60+int(b))
    return 0


def row(title,url,*,thumbnail=None,duration=0,published=None,creator=None,provider):
    url=public_url(url)
    if not url or document_page(url) or not isinstance(title,str) or not title.strip():
        return None
    domain=urlsplit(url).hostname
    return {"title":title.strip()[:300],"url":url,"domain":domain,
        "content_type":"video","thumbnail_url":public_url(thumbnail),
        "duration":str(duration_seconds(duration)) if duration_seconds(duration) else None,
        "published_at":published[:40] if isinstance(published,str) else None,
        "creator":creator.strip()[:160] if isinstance(creator,str) else "",
        "source_label":provider,"playback_policy":"source_page_only"}


def video_navigation_url(url):
    p=urlsplit(url)
    parts=set(unquote(p.path).casefold().split("/"))
    if parts & {"search","category","categories","tag","tags","hashtags","playlist","playlists"}:
        return True
    return any(k.casefold() in {"search","search_query","title_op","sort","order","page","offset"}
               for k,_ in parse_qsl(p.query,keep_blank_values=True))


def specific_video_metadata(title,url,thumbnail):
    """Conservative branding/navigation rejection, not a playback or safety check."""
    if not isinstance(title,str) or not title.strip() or video_navigation_url(url):
        return False
    host=urlsplit(url).hostname or ""
    title_key="".join(c for c in title.casefold() if c.isalnum())
    # Compare a whole title with host labels, not substrings of real titles.
    host_keys={"".join(c for c in label.casefold() if c.isalnum())
               for label in host.split(".")[:-1] if label not in ("www","com","co","org","net")}
    if title_key and title_key in host_keys:
        return False
    if thumbnail:
        image_path=unquote(urlsplit(thumbnail).path).casefold()
        if re.search(r"(?:^|[^a-z0-9])(?:logo|logos|banner|banners|avatar|avatars|favicon|placeholder|defaultimage|largedisplay)(?:[^a-z0-9]|$)",image_path):
            return False
    return True


def indexed_rows(payload):
    out=[]
    for item in payload["results"]:
        if item.get("content_type")!="video":
            continue
        url=public_url(item.get("url"))
        # Legacy index classification also accepts embedded videos in articles.
        # Admit only watch-shaped pages with actual video metadata for now.
        if not url or document_page(url):
            continue
        if not (public_url(item.get("thumbnail_url")) or duration_seconds(item.get("duration"))):
            continue
        candidate=row(item.get("title"),url,thumbnail=item.get("thumbnail_url"),
            duration=item.get("duration"),published=item.get("published_at"),provider="Mobster Index")
        if candidate and specific_video_metadata(candidate["title"],url,candidate["thumbnail_url"]):
            out.append(candidate)
    return out


def read_json(opener,url,limit=MAX_BYTES):
    with opener.open(Request(url,headers={"Accept":"application/json","User-Agent":"MobsterVideoSearch/1.0"}),timeout=3.5) as response:
        data=response.read(limit+1)
    if len(data)>limit: raise ValueError("oversized video metadata")
    return json.loads(data)


def peertube_page(opener,query,page,count,*,evidence=False):
    data=read_json(opener,PEERTUBE+"?"+urlencode({"search":query,"start":page*count,
        "count":count,"sort":"-match","nsfw":"false"}))
    if not isinstance(data,dict) or not isinstance(data.get("data"),list) or len(data["data"])>count or type(data.get("total")) is not int:
        raise ValueError("invalid PeerTube page")
    out=[]
    for raw in data["data"]:
        video=normalize_video(raw,"home")
        if not video: continue
        p=urlsplit(video["sourcePage"])
        # The thumbnail path is only used as metadata; no server-side fetch.
        thumb=raw.get("thumbnailPath")
        if isinstance(thumb,str) and thumb.startswith("/") and not thumb.startswith("//"):
            thumb=urlunsplit(("https",p.hostname,thumb,"",""))
        else: thumb=None
        candidate=row(video["title"],video["sourcePage"],thumbnail=thumb,
            duration=raw.get("duration"),published=raw.get("publishedAt"),
            creator=video.get("creator"),provider="PeerTube")
        if candidate:
            if evidence:
                candidate['provider_video_uuid']=video['id'].split(':',1)[1]
            out.append(candidate)
    return out,(page+1)*count<data["total"] and bool(data["data"])


def archive_page(opener,query,page,count,*,discovery_recall=False):
    # Escape Lucene syntax; do not accept a caller-supplied provider expression.
    literal=re.sub(r"[^\w\s]"," ",query,flags=re.UNICODE).strip()
    if not literal: return [],False
    # Archive movie items are a media catalogue, not article hits. Public
    # item pages only: no file resolution or claims about downloadable rights.
    # Retrieve by entity words, not an exact season spelling. Relevance then
    # recognizes S1E6, Season 1 Episode 6 and Series 1: Episode 6 alike.
    terms=entity_terms(literal) or tokens(literal)
    terms=terms[:24]
    if not terms: return [],False
    title_query=" AND ".join('title:"'+term+'"' for term in terms)
    # Demand discovery may recall a movie even when its title omits part
    # of a natural-language request. One bounded documented Boolean query,
    # not additional requests. Original full-query rank and publisher
    # verification are unchanged; numbered/structured intents stay exact.
    projected=topic_query(literal) if discovery_recall else literal
    unique=list(dict.fromkeys(tokens(projected) if projected!=literal else terms))
    broad=discovery_recall and len(unique)>=3 and not any(ch.isdigit() for ch in literal)
    if broad:
        recall_terms=unique[:6]
        minimum=max(2,(len(recall_terms)*3+4)//5)
        title_query=" OR ".join("("+ " AND ".join('title:"'+t+'"' for t in subset)+")"
                                 for subset in combinations(recall_terms,minimum))
    params=[("q",'mediatype:movies AND ('+title_query+') AND NOT access-restricted-item:true'),
        ("fl[]","identifier"),("fl[]","title"),("fl[]","creator"),("fl[]","date"),
        ("fl[]","mediatype"),("fl[]","runtime"),("rows",count),("page",page+1),("output","json")]
    # Preserve old interactive archive sorting; recall uses its default
    # search order instead of popularity-dominated broad matches.
    if not broad:
        params.extend([("sort[]","downloads desc"),("sort[]","identifier asc")])
    data=read_json(opener,ARCHIVE+"?"+urlencode(params))
    result=data["response"]; docs=result["docs"]; total=result["numFound"]
    if not isinstance(docs,list) or len(docs)>count or type(total) is not int: raise ValueError("invalid Archive page")
    out=[]
    for doc in docs:
        if not isinstance(doc,dict) or doc.get("mediatype")!="movies": continue
        identity=doc.get("identifier")
        if not isinstance(identity,str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,180}",identity): continue
        creator=doc.get("creator")
        if isinstance(creator,list): creator=next((c for c in creator if isinstance(c,str)),"")
        candidate=row(doc.get("title"),"https://archive.org/details/"+identity,
            thumbnail="https://archive.org/services/img/"+identity,duration=doc.get("runtime"),
            published=doc.get("date"),creator=creator,provider="Internet Archive")
        if candidate: out.append(candidate)
    return out,(page+1)*count<total and bool(docs)


def tokens(value):
    """Preserve combining marks in Hindi/Urdu and other scripts."""
    out=[]; current=[]
    for ch in unicodedata.normalize("NFKC",value).casefold():
        category=unicodedata.category(ch)
        if category[0] in {"L","N"} or (category[0]=="M" and current):
            current.append(ch)
        elif current:
            word="".join(current)
            if word not in _STOP: out.append(word)
            current=[]
    if current:
        word="".join(current)
        if word not in _STOP: out.append(word)
    return out


def topic_query(query):
    """Conservative topic projection of an ordinary natural-language question.

    Drop only a recognized leading question frame, never a topic/entity
    word. Preserve numbered intents, short titles, other scripts and the
    original query for exact-title scoring and privacy accounting.
    """
    if any(ch.isdigit() for ch in query):
        return query
    normalized=unicodedata.normalize("NFKC",query).strip()
    # A possessive joins two known concepts in Hindi/Urdu. Do not
    # delete particles globally from names, titles or outbound queries.
    words=normalized.casefold().split()
    if 3<=len(words)<=24:
        parts=[w for i,w in enumerate(words) if not (
            w in {'का','की','के','کا','کی','کے'} and 0<i<len(words)-1
            and topic_concept(words[i-1]) and topic_concept(words[i+1]))]
        if parts!=words:
            return ' '.join(parts)
    match=re.match(r"^(?:how (?:do|does|did|can|could|to)|why (?:do|does|did|can)|what (?:is|are))\s+(.+)$",
                   normalized,re.I)
    if match and len(tokens(match.group(1)))>=3:
        return match.group(1)
    return query


def episode(value):
    m=_EPISODE.search(value)
    return tuple(int(v) for v in m.groups()) if m else None


def season_intent(value):
    pair = episode(value)
    if pair:
        return pair[0]
    match = _SEASON.search(value)
    return int(match.group(1)) if match else None


def entity_terms(value):
    """Strip structured season/episode markers, not arbitrary numbers."""
    return tokens(_SEASON.sub(" ", _EPISODE.sub(" ", value)))


def _is_cjk(ch):
    cp=ord(ch)
    return any(lo<=cp<=hi for lo,hi in ((0x3041,0x309f),(0x30a1,0x30ff),
        (0x3400,0x4dbf),(0x4e00,0x9fff),(0xf900,0xfaff),(0xac00,0xd7a3),(0x20000,0x2fa1f)))


def cjk_query_parts(query):
    """Separate bounded CJK words from other whole-token query terms."""
    parts=tokens(query)
    cjk=[part for part in parts if all(_is_cjk(ch) for ch in part)]
    other=[part for part in parts if not all(_is_cjk(ch) for ch in part)]
    if not cjk or sum(map(len,cjk))>32 or len(parts)>24:
        return [],[]
    return cjk,other


def _cjk_title_match(query,title):
    cjk,other=cjk_query_parts(query)
    if not cjk:
        return None
    normalized=unicodedata.normalize("NFKC",title).casefold()
    # Substring matching is limited to CJK terms. Latin and other terms,
    # especially numbers and names, still require complete token matches.
    return all(part in normalized for part in cjk) and set(other)<=set(tokens(title))


def relevance(query,candidate):
    title=candidate["title"]
    requested=episode(query); observed=episode(title)
    requested_season=season_intent(query)
    if requested and observed and observed!=requested: return None
    if requested_season is not None and season_intent(title)!=requested_season: return None
    if requested_season is None:
        cjk=_cjk_title_match(query,title)
        if cjk is not None:
            if not cjk: return None
            normalized_query=unicodedata.normalize("NFKC",query).casefold().strip()
            normalized_title=unicodedata.normalize("NFKC",title).casefold().strip()
            return 90 if normalized_query==normalized_title else 75
    q=entity_terms(query) if requested_season is not None else tokens(topic_query(query))
    t=entity_terms(title) if requested_season is not None else tokens(title)
    if not q: q=tokens(query)
    if not q: return None
    # A numbered request must not gain relevance by silently dropping its
    # number, even when recalled by a provider or optional vector lane.
    if not {word for word in q if word.isdecimal()} <= set(t):
        return None
    common=set(q)&set(t)
    coverage=len(common)/len(set(q))
    if coverage < 1 and requested_season is None:
        if expanded_match(q,t):
            return 40
        if '#' in title and (groups:=hashtag_groups(q)):
            tags=set(re.findall(r'(?<!\w)#([a-z]{6,50})(?!\w)',unicodedata.normalize('NFKC',title).casefold()))
            if tags and all(set(t).intersection(aliases) or tags.intersection(compounds)
                            for aliases,compounds in zip(concept_groups(q),groups)):
                return 35
        if spelling_match(q,t):
            return 30
    if not common or coverage<0.6:
        return None
    if coverage < 1:
        # A complete concept or spelling match must beat an incomplete
        # literal match. Numbered episode/season requests require the
        # entire requested entity, as the durable lexical lane already does.
        if requested_season is not None:
            return None
        return round(20*coverage)
    prefix=t[:len(q)]==q
    # Match whole consecutive tokens, not substrings such as 'car' in 'carpet'.
    phrase=any(t[i:i+len(q)]==q for i in range(len(t)-len(q)+1))
    score=round(60*coverage)+15*int(phrase)+10*int(prefix)
    # Exact normalized titles outrank longer titles that merely start with
    # the query. Keep equal scores stable for upstream quality signals.
    if not requested and t==q:
        score+=10
    if not requested and requested_season is None and topic_query(query)!=query and t==tokens(query):
        # An exact original question-title remains stronger than a topic match.
        score=max(score,100)
    if requested_season is not None and not requested:
        score+=30
    if requested:
        score+=50 if observed==requested else 0
        if observed==requested:
            requested_entity=tokens(query[:_EPISODE.search(query).start()])
            observed_entity=tokens(title[:_EPISODE.search(title).start()])
            if requested_entity and observed_entity==requested_entity: score+=30
            elif requested_entity and observed_entity and observed_entity!=requested_entity: score-=15
        # A request for an episode review/trailer/clip is not a full-episode
        # request. Do not penalize the format the user explicitly searched for.
        formats={"review","recap","reaction","trailer","clip","explained"}
        requested_formats=formats & set(q)
        observed_formats=formats & set(t)
        d=duration_seconds(candidate.get("duration"))
        if requested_formats:
            if requested_formats<=observed_formats: score+=20
            else: score-=20
        else:
            if observed==requested and d>=900: score+=10
            elif d and d<300: score-=10
            if observed_formats: score-=20
    return max(0,score)


def identity(url):
    p=urlsplit(url); host=p.hostname or ""
    # Strip only tracking parameters, never identifiers (e.g. YouTube v).
    pairs=[(k,v) for k,v in parse_qsl(p.query,keep_blank_values=True)
           if not k.lower().startswith("utm_") and k.lower() not in {"fbclid","gclid","si"}]
    if host in {"youtube.com","www.youtube.com","m.youtube.com","youtu.be"}:
        path=p.path.strip("/").split("/")
        vid=path[0] if host=="youtu.be" else (path[1] if len(path)==2 and path[0] in {"shorts","live","embed"} else dict(pairs).get("v"))
        if vid and re.fullmatch(r"[A-Za-z0-9_-]{11}",vid): return "youtube:"+vid
    return urlunsplit((p.scheme,host.removeprefix("www."),p.path.rstrip("/") or "/",urlencode(sorted(pairs)),""))


def suggestion_terms(query):
    """A bounded final-word prefix, only for autocomplete (not submitted search)."""
    words=tokens(query)
    normalized=unicodedata.normalize("NFKC",query).casefold()
    if (not words or len(words)>8 or episode(query) or
            any(_is_cjk(ch) for ch in normalized) or
            not normalized.endswith(words[-1]) or
            not re.fullmatch(r"[a-z]{3,40}",words[-1]) or
            any(not re.fullmatch(r"[a-z0-9]{1,40}",word) for word in words[:-1])):
        return None
    return words


def suggestion_relevance(query,candidate):
    score=relevance(query,candidate)
    if score is not None:
        return score
    words=suggestion_terms(query)
    if not words:
        return None
    title=tokens(candidate["title"])
    if set(words[:-1])<=set(title) and any(word.startswith(words[-1]) for word in title):
        return 15
    return None


def intent_conflict(query, title):
    # Apply before optional semantic recall, so that recall cannot override
    # an explicit whole-work or numbered episode request.
    formats = {"review", "recap", "reaction", "trailer", "teaser", "clip", "explained", "preview"}
    requested = episode(query)
    words = set(tokens(query))
    full = bool(re.search(r"\bfull\b",query,re.I))
    if requested and episode(title) != requested:
        return True
    season=season_intent(query)
    if season is not None and season_intent(title)!=season:
        return True
    return bool((full or requested) and not words & formats and set(tokens(title)) & formats)


def contextual_query(query):
    """Bound contextual recall to ordinary lexical intent; preserve strict title routes."""
    words=tokens(query)
    if (not 1<=len(words)<=24 or any(ch.isdigit() for ch in query)
            or episode(query) or season_intent(query) is not None
            or cjk_query_parts(query)[0] or re.search(r"\bfull\b",query,re.I)):
        return False
    return True


def contextual_relevance(query,item):
    # Only the existing trusted serving index attaches publisher context.
    # Require all literal tokens or known concepts, not arbitrary partial overlap.
    description=item.get("_publisher_description")
    if not isinstance(description,str) or not description or not contextual_query(query):
        return None
    words=set(tokens(topic_query(query)))
    title_words=set(tokens(item["title"]))
    description_words=set(tokens(description))
    combined=title_words|description_words
    if words<=combined and words-title_words:
        return 28
    # Known aliases can be mixed independently across languages and fields;
    # all original concepts still have to match. Never translate unknown names.
    query_words=tokens(topic_query(query))
    if expanded_match(query_words,combined) and not expanded_match(query_words,title_words):
        return 27
    return None


def rank(query,rows,*,semantic_keys=(),suggestions=False):
    best={}
    # Similarity alone can confuse short queries in different scripts.
    # Require evidence for known explicit topics before accepting a
    # semantic-only candidate. Keep open vocabulary for unknown subjects.
    anchors={c for w in tokens(query) if (c:=topic_concept(w))} if semantic_keys else set()
    subjects={w for w in tokens(topic_query(query)) if w.isascii() and w.isalpha()
              and len(w)>=3 and not topic_concept(w)} if anchors else set()
    for item in rows:
        if not suggestions and intent_conflict(query, item["title"]):
            continue
        score=(suggestion_relevance if suggestions else relevance)(query,item)
        if not suggestions:
            contextual=contextual_relevance(query,item)
            if contextual is not None and (score is None or contextual>score):
                score=contextual
        key=identity(item["url"])
        # Only the trusted optional pretrained lane may admit a cross-language
        # match. Keep it below lexical/explicit alias matches and never for IDs.
        if key in semantic_keys and anchors and (score is None or score<20):
            evidence=tokens(item['title']+' '+(item.get('_publisher_description') or ''))
            if not anchors.issubset({topic_concept(w) for w in evidence}):
                continue
            # A matching language or format cannot stand in for the
            # subject of a same-script search. Preserve cross-script names.
            if (subjects and subjects.isdisjoint(evidence)
                    and any(w.isascii() and w.isalpha() for w in tokens(item['title']))):
                continue
        if score is None and key in semantic_keys and not episode(query) and not any(ch.isdigit() for ch in query):
            score=25
        if score is None: continue
        previous=best.get(key)
        if previous is None or score>previous["relevance_tier"]:
            best[key]=dict(item,relevance_tier=score,video_id=hashlib.sha256(key.encode()).hexdigest())
            best[key].pop("_publisher_description",None)
    # Python sort is stable: preserve the upstream index ranking (BM25,
    # authority, freshness) within equal query-intent relevance tiers.
    ranked=sorted(best.values(),key=lambda r:-r["relevance_tier"])
    return diversify(ranked)


def diversify(ranked):
    """Preserve tier priority and within-publisher order, including reranks."""
    output=[]
    tiers={}
    for candidate in ranked:
        tiers.setdefault(candidate["relevance_tier"],[]).append(candidate)
    for score in sorted(tiers,reverse=True):
        groups={}
        for candidate in tiers[score]:
            domain=candidate.get("domain")
            # Bare and www aliases are one publisher, not extra diversity.
            key=domain.removeprefix("www.") if domain else candidate["video_id"]
            groups.setdefault(key,[]).append(candidate)
        while groups:
            for key in list(groups):
                output.append(groups[key].pop(0))
                if not groups[key]: del groups[key]
    return output


def gather(lanes,deadline=6.5):
    """Bound concurrent provider calls and preserve partial failures."""
    futures={}; failed=[]; completed={}
    for name,fn in lanes:
        if not _SLOTS.acquire(blocking=False):
            failed.append(name); continue
        try:
            f=_POOL.submit(fn)
            f.add_done_callback(lambda _: _SLOTS.release())
            futures[f]=name
        except Exception:
            _SLOTS.release(); failed.append(name)
    done,pending=wait(futures,timeout=deadline)
    for f in done:
        try: completed[futures[f]]=f.result()
        except Exception: failed.append(futures[f])
    for f in pending:
        f.cancel(); failed.append(futures[f])
    # wait() returns a set: completion order must never decide equal-tier
    # ranking or which copy of a canonical video survives deduplication.
    return ({name:completed[name] for name,_ in lanes if name in completed},
            [name for name,_ in lanes if name in failed])
