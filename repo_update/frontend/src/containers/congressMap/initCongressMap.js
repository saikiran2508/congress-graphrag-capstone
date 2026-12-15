/**
 * @file All behaviour of the Congress map, written with d3 and topojson.
 * - State and district map with each member of Congress as a dot (filters: Congress, chamber, party).
 * - Graph view, 119th Congress Senate only: draws the co-sponsorship network from
 *   senateGraph119.json (exported from the Neptune graph: Senator nodes and CO_SPONSORS_WITH
 *   edges). It has a minimum-shared-bills slider, a partner list and a shared-bills card that
 *   loads from /reps/bills/shared.
 * - Rep card with the AI chat panel (POST /reps/ai/chat), likes/dislikes votes, comments,
 *   and age, gender and party charts.
 * All data calls go to the reps API at REPS_API (see constants.js).
 *
 * Graph/Bills view (co-sponsor lines, partner list, slider) and Neptune export: Aditi Reddy Doma
 */
import * as d3 from 'd3';
import { feature as topojsonFeature } from 'topojson-client';
import {
  DISTRICTS,
  ABBR_TO_NAME,
  NAME_TO_ABBR,
  DEFAULT_COLORS,
  STATIC_HOUSE,
  STATIC_SENATE,
  BADGE_OFFSETS,
  REPS_API,
  TOXICITY_ADMIN_EMAIL,
  partyColor,
  normalizePartyName,
  normalizeGenderLabel,
  GENDER_COLOR_MALE,
  GENDER_COLOR_FEMALE,
  PARTY_COLOR_UNKNOWN,
} from './constants';
import SENATE_GRAPH from './senateGraph119.json';

/**
 * Build the Congress map inside a container element and start all its features.
 * @param {HTMLElement} root - Element that already holds CONGRESS_MAP_MARKUP.
 * @param {Object} [options] - Callbacks from the React page (login requests, toxicity
 *   warnings, rep-card events, user info).
 * @returns {{destroy: Function, refreshAuth: Function}} `destroy` removes listeners and
 *   observers; `refreshAuth` updates the map after the user signs in or out.
 */
export function initCongressMap(root, options = {}) {
  const el = (id) => root.querySelector('#' + id);
  const mapEl = root.querySelector('#map');
  let pendingRankRep = null;
  let pendingRankSelectId = null;
  let currentRepsList = [];
  let resizeObserver = null;
  let mapPartyTallyExpanded = false; // Party dropdown closed by default
  let selectedMapPartyKey = null;    // null = All
  let selectedMapPartyLabel = "All";
  const cleanupFns = [];

  function addCleanup(fn) { cleanupFns.push(fn); }

  
  function notifyRepCardOpened(){
    options.onRepCardOpened?.();
  }
  
  function scheduleNotifyParentHeight(){}
  
  const customSelectRegistry = new Map();
  
  function closeAllCustomSelects(exceptRoot){
    root.querySelectorAll(".custom-select.open").forEach(el=>{
      if(!exceptRoot || el!==exceptRoot) el.classList.remove("open");
    });
    customSelectRegistry.forEach(({root, trigger})=>{
      if(!exceptRoot || root!==exceptRoot) trigger.setAttribute("aria-expanded","false");
    });
  }
  
  function syncCustomSelectTrigger(selectEl){
    const entry=customSelectRegistry.get(selectEl.id);
    if(!entry) return;
    const opt=selectEl.options[selectEl.selectedIndex];
    entry.trigger.textContent=opt?opt.textContent:"";
    entry.menu.querySelectorAll(".custom-select-option").forEach(el=>{
      el.classList.toggle("selected", el.dataset.value===selectEl.value);
    });
    fitCustomSelectWidth(selectEl);
  }
  
  function fitCustomSelectWidth(selectEl){
    const entry=customSelectRegistry.get(selectEl.id);
    if(!entry) return;
    const {root}=entry;
    const measure=document.createElement("span");
    measure.className="custom-select-width-measure";
    root.appendChild(measure);
    let maxWidth=0;
    [...selectEl.options].forEach(opt=>{
      measure.textContent=opt.textContent;
      maxWidth=Math.max(maxWidth, measure.offsetWidth);
    });
    root.removeChild(measure);
    root.style.width=maxWidth ? `${maxWidth}px` : "";
  }

  function refreshCustomSelect(selectEl){
    const entry=customSelectRegistry.get(selectEl.id);
    if(!entry) return;
    entry.menu.innerHTML="";
    [...selectEl.options].forEach(opt=>{
      if(opt.hidden || opt.disabled) return;
      const li=document.createElement("li");
      li.className="custom-select-option";
      li.dataset.value=opt.value;
      li.textContent=opt.textContent;
      li.setAttribute("role","option");
      if(opt.value===selectEl.value) li.classList.add("selected");
      li.addEventListener("click",(e)=>{
        e.stopPropagation();
        selectEl.value=opt.value;
        syncCustomSelectTrigger(selectEl);
        closeAllCustomSelects();
        selectEl.dispatchEvent(new Event("change",{bubbles:true}));
      });
      entry.menu.appendChild(li);
    });
    syncCustomSelectTrigger(selectEl);
    fitCustomSelectWidth(selectEl);
  }
  
  function initCustomSelect(selectEl){
    if(selectEl.dataset.customized) return;
    selectEl.dataset.customized="1";
    selectEl.classList.add("control-group-native-select");
    selectEl.tabIndex=-1;
  
    const root=document.createElement("div");
    root.className="custom-select";
    selectEl.parentNode.insertBefore(root, selectEl);
    root.appendChild(selectEl);
  
    const trigger=document.createElement("button");
    trigger.type="button";
    trigger.className="custom-select-trigger";
    trigger.setAttribute("aria-haspopup","listbox");
    trigger.setAttribute("aria-expanded","false");
    root.appendChild(trigger);
  
    const menu=document.createElement("ul");
    menu.className="custom-select-menu";
    menu.setAttribute("role","listbox");
    root.appendChild(menu);
  
    customSelectRegistry.set(selectEl.id, {root, trigger, menu});
  
    trigger.addEventListener("click",(e)=>{
      e.stopPropagation();
      const isOpen=root.classList.contains("open");
      closeAllCustomSelects();
      const willOpen=!isOpen;
      root.classList.toggle("open", willOpen);
      trigger.setAttribute("aria-expanded", String(willOpen));
      // macOS overlay scrollbars stay hidden until a scroll happens — nudge so the
      // thumb is visible/draggable as soon as the Term menu opens.
      if(willOpen && selectEl.id==="congress-select"){
        requestAnimationFrame(()=>{
          const y=menu.scrollTop;
          menu.scrollTop=y+1;
          menu.scrollTop=y;
        });
      }
    });
  
    refreshCustomSelect(selectEl);
  }
  
  function collapsePartyTally(){
    if(!mapPartyTallyExpanded) return;
    mapPartyTallyExpanded=false;
    const tally=el("state-party-tally");
    if(!tally) return;
    tally.classList.add("is-collapsed");
    tally.querySelector(".state-party-tally-toggle")?.setAttribute("aria-expanded","false");
  }

  function onDocumentClick(){
    closeAllCustomSelects();
    collapsePartyTally();
  }
  function onDocumentKeydown(e){
    if(e.key==="Escape"){
      closeAllCustomSelects();
      collapsePartyTally();
    }
  }
  
  function initHeaderCustomSelects(){
    ["chamber-select","congress-select","view-select","most-likes-select","most-dislikes-select"].forEach(id=>{
      const sel=el(id);
      if(sel) initCustomSelect(sel);
    });
  }
  
  function syncRepListHeight(){
    const layout = el("map-layout");
    const mapCard = el("map-card");
    const nameList = el("name-list");
    if (!layout || !mapCard || !nameList) return;

    const sideBySide=(
      (layout.classList.contains("is-zoomed") || layout.classList.contains("is-bills-partners"))
      && nameList.classList.contains("visible")
    );
    if (!sideBySide) {
      nameList.style.maxHeight = "";
      return;
    }
  
    if (window.matchMedia("(max-width: 767px)").matches) {
      nameList.style.maxHeight = "";
      return;
    }
  
    const mapHeight = mapCard.offsetHeight;
    if (mapHeight > 0) {
      nameList.style.maxHeight = `${mapHeight}px`;
    }
  }
  
  function onWindowResize(){
    syncRepListHeight();
  }
  
  let allReps=[], repCounts={...STATIC_SENATE}, isZoomed=false, geoFeatures=null;
  let voteSummary={}, zoomedStateAbbr=null, zoomedScale=1;
  let mapSeatsHouse=null, mapSeatsSenate=null;
  let mapMembersHouse=null, mapMembersSenate=null;
  let mapPartyHouse=[], mapPartySenate=[];
  const projection = d3.geoAlbersUsa().scale(1300).translate([487,310]);
  const flatPath = d3.geoPath();
  
  // Populate congress dropdown from REPS_API (fallback to full list)
  const congressSel = el("congress-select");
  function ordinal(n){const s=["th","st","nd","rd"],v=n%100;return n+(s[(v-20)%10]||s[v]||s[0]);}
  
  const CONGRESS_CACHE_KEY = "congressMapCongresses";
  const CONGRESS_CACHE_TTL_MS = 7 * 24 * 60 * 60 * 1000;
  
  async function populateCongressSelect(){
    congressSel.innerHTML="";
    let congresses=[];
    try{
      const cached=JSON.parse(localStorage.getItem(CONGRESS_CACHE_KEY)||"null");
      if(cached?.expires > Date.now() && Array.isArray(cached.values) && cached.values.length){
        congresses=cached.values;
      }
    }catch(e){}
    if(!congresses.length){
      try{
        const res=await fetch(`${REPS_API}/reps/congresses`);
        if(res.ok){
          const data=await res.json();
          congresses=(data.congresses||[]).map(Number).filter(Boolean);
          if(congresses.length){
            localStorage.setItem(CONGRESS_CACHE_KEY, JSON.stringify({
              expires: Date.now() + CONGRESS_CACHE_TTL_MS,
              values: congresses
            }));
          }
        }
      }catch(e){}
    }
    if(!congresses.length){
      for(let i=119;i>=1;i--) congresses.push(i);
    }
    congresses.forEach((num,idx)=>{
      const start=1789+(num-1)*2;
      const end=start+2;
      const o=document.createElement("option");
      o.value=num;
      o.textContent=`${ordinal(num)} · ${start}–${end}`;
      if(idx===0) o.selected=true;
      congressSel.appendChild(o);
    });
    refreshCustomSelect(congressSel);
  }
  
  const W=975, H=610;
  const svg=d3.select(mapEl).append("svg").attr("viewBox",[0,0,W,H]).style("width","100%").style("height","auto");
  svg.on("dblclick", () => { if (isZoomed) zoomOut(); });
  const statesG = svg.append("g").attr("stroke","#fff").attr("stroke-width",1);
  const badgeG  = svg.append("g");
  const dotsG   = svg.append("g");

  // ---------- Graph view (co-sponsorship network): 119th Congress, Senate only ----------
  // Data: senateGraph119.json, exported from the Neptune graph (Senator nodes + CO_SPONSORS_WITH edges).
  const GRAPH_CONGRESS="119";
  const GRAPH_TOP_N=Infinity;                 // draw every co-sponsor partner
  const graphG=svg.append("g").attr("class","graph-layer").style("display","none");
  const graphEdgesG=graphG.append("g");
  const graphDotsG=graphG.append("g");
  const graphNeighbors=(()=>{
    const ids=(SENATE_GRAPH.s||[]).map((row)=>row[0]);
    const m=new Map(ids.map((id)=>[id,[]]));
    (SENATE_GRAPH.e||[]).forEach(([a,b,shared,w])=>{
      m.get(ids[a])?.push({ id:ids[b], shared, w });
      m.get(ids[b])?.push({ id:ids[a], shared, w });
    });
    m.forEach((list)=>list.sort((x,y)=>y.w-x.w));
    return m;
  })();
  let mapMode="party";
  let graphSelectedId=null;
  let graphMinShared=0;         // Cosponsors slider: only edges with shared > this
  let mapModeBtn=null;
  let graphSliderWrap=null, graphSliderInput=null, graphSliderValue=null;
  let graphPartnerList=[];      // [{ rep, shared, w }] for the selected senator
  let sharedBillsRequestId=0;
  let sharedBillsPartnerId=null; // cosponsor bioguide currently shown in shared-bills card
  let sharedBillsRows=[];
  let sharedBillsSort={ key:"introduced", dir:"desc" };

  function graphEligible(){ return String(getCongress())===GRAPH_CONGRESS && getChamber()==="senate"; }
  function graphActive(){ return mapMode==="graph" && graphEligible(); }
  function pastelFill(feature){
    const name=feature?.properties?.name;
    const abbr=NAME_TO_ABBR[name];
    return DEFAULT_COLORS[name] || DEFAULT_COLORS[abbr] || PARTY_COLOR_UNKNOWN;
  }
  function showGraphTip(e, text){
    d3.select(".dot-tooltip").remove();
    d3.select("body").append("div").attr("class","dot-tooltip").text(text)
      .style("left",(e.clientX+12)+"px").style("top",(e.clientY-32)+"px");
  }
  function moveGraphTip(e){ d3.select(".dot-tooltip").style("left",(e.clientX+12)+"px").style("top",(e.clientY-32)+"px"); }
  function hideGraphTip(){ d3.select(".dot-tooltip").remove(); }

  function positionMapTip(sel, e){
    const node=sel.node();
    if(!node) return;
    const pad=12;
    const rect=node.getBoundingClientRect();
    let left=e.clientX+pad;
    let top=e.clientY-Math.min(rect.height, window.innerHeight*0.5)-8;
    if(top<8) top=e.clientY+pad;
    if(top+rect.height>window.innerHeight-8){
      top=Math.max(8, window.innerHeight-rect.height-8);
    }
    if(left+rect.width>window.innerWidth-8) left=Math.max(8, e.clientX-rect.width-pad);
    if(left<8) left=8;
    sel.style("left",`${left}px`).style("top",`${top}px`);
  }

  let stateHoverHideTimer=null;
  function cancelStateHoverHide(){
    if(stateHoverHideTimer){
      clearTimeout(stateHoverHideTimer);
      stateHoverHideTimer=null;
    }
  }

  function hideStateHoverTip(immediate=false){
    cancelStateHoverHide();
    const remove=()=>d3.select(".state-hover-tip").remove();
    if(immediate){
      remove();
      return;
    }
    // Brief delay so the pointer can move onto the tip to scroll long lists (e.g. California).
    stateHoverHideTimer=setTimeout(remove, 120);
  }

  function showStateHoverTip(e, feature){
    if(isZoomed) return;
    const abbr=NAME_TO_ABBR[feature?.properties?.name];
    if(!abbr){ hideStateHoverTip(true); return; }
    const reps=sortRepsForDisplay(allReps.filter((r)=>r.state===abbr));
    const stateName=feature.properties.name || abbr;
    cancelStateHoverHide();
    hideGraphTip();
    d3.select(".state-hover-tip").remove();
    const tip=d3.select("body").append("div").attr("class","state-hover-tip dot-tooltip");
    const tipNode=tip.node();
    tipNode.addEventListener("mouseenter", cancelStateHoverHide);
    tipNode.addEventListener("mouseleave", ()=>hideStateHoverTip(true));
    const title=document.createElement("div");
    title.className="state-hover-tip-title";
    title.textContent=reps.length ? `${stateName} · ${reps.length}` : stateName;
    tipNode.appendChild(title);
    if(!reps.length){
      const empty=document.createElement("div");
      empty.className="state-hover-tip-empty";
      empty.textContent="No members";
      tipNode.appendChild(empty);
    }else{
      const list=document.createElement("ul");
      list.className="state-hover-tip-list";
      reps.forEach((rep)=>{
        const li=document.createElement("li");
        li.className="state-hover-tip-item";
        const dot=document.createElement("span");
        dot.className="state-hover-tip-dot";
        dot.style.background=partyColor(rep.party||"?");
        const name=document.createElement("span");
        name.textContent=rep.name||"Unknown";
        li.appendChild(dot);
        li.appendChild(name);
        list.appendChild(li);
      });
      tipNode.appendChild(list);
      // After layout, mark long lists so we can show a scroll hint.
      requestAnimationFrame(()=>{
        if(list.scrollHeight>list.clientHeight+1){
          tipNode.classList.add("is-scrollable");
          const hint=document.createElement("div");
          hint.className="state-hover-tip-hint";
          hint.textContent="Scroll for more";
          title.insertAdjacentElement("afterend", hint);
        }
      });
    }
    positionMapTip(tip, e);
  }

  function moveStateHoverTip(e){
    const tip=d3.select(".state-hover-tip");
    if(tip.empty()) return;
    // Don't jump the tip while the user is scrolling inside it.
    if(tip.node()?.matches(":hover")) return;
    positionMapTip(tip, e);
  }

  function scrollStateHoverTip(e){
    const list=document.querySelector(".state-hover-tip-list");
    if(!list) return false;
    const canScroll=list.scrollHeight>list.clientHeight+1;
    if(!canScroll) return false;
    e.preventDefault();
    e.stopPropagation();
    list.scrollTop+=e.deltaY;
    return true;
  }

  // One dot per senator, spread side by side around the state's badge position.
  function graphDotPositions(){
    const byState=new Map();
    allReps.forEach((rep)=>{
      if(!rep.state || !rep.bioguideId) return;
      if(!byState.has(rep.state)) byState.set(rep.state, []);
      byState.get(rep.state).push(rep);
    });
    const pos=new Map();
    (geoFeatures||[]).forEach((f)=>{
      const abbr=NAME_TO_ABBR[f.properties.name];
      const reps=byState.get(abbr);
      if(!reps) return;
      const c=flatPath.centroid(f);
      if(!c || isNaN(c[0])) return;
      const [ox,oy]=BADGE_OFFSETS[abbr]||[0,0];
      const gap=12;
      reps.forEach((rep,k)=>{
        pos.set(rep.bioguideId, { rep, k, x:c[0]+ox+(k-(reps.length-1)/2)*gap, y:c[1]+oy });
      });
    });
    return pos;
  }

  function clearBillsPartnerPanel(){
    const layout=el("map-layout");
    layout?.classList.remove("is-bills-partners");
    if(!isZoomed) el("name-list")?.classList.remove("visible");
  }

  function syncBillsPartnerPanel(){
    const list=el("name-list");
    const layout=el("map-layout");
    const title=el("name-list-title");
    const items=el("name-list-items");
    if(!list || !layout || !title || !items) return;

    // Keep the panel open while a senator is selected, even if the Cosponsors
    // slider filters the list down to zero partners.
    if(isZoomed || !graphActive() || !graphSelectedId){
      clearBillsPartnerPanel();
      return;
    }

    const selectedRep=allReps.find((r)=>r.bioguideId===graphSelectedId);
    const selectedName=selectedRep?.name ? escapeHtml(selectedRep.name) : "";
    const selectedColor=partyColor(selectedRep?.party||"?");
    title.innerHTML=selectedName
      ? `<span class="name-list-title-label">Cosponsors</span><span class="name-list-title-person"><span class="name-dot" style="background:${selectedColor}" aria-hidden="true"></span><span class="name-list-title-name">${selectedName}</span></span>`
      : `<span class="name-list-title-label">Cosponsors</span>`;
    items.innerHTML=graphPartnerList.length
      ? graphPartnerList.map(({rep, shared}, i)=>{
          const color=partyColor(rep.party||"?");
          const partnerId=escapeHtml(rep.bioguideId||"");
          return `<div class="name-list-item" data-partner-idx="${i}" data-partner-id="${partnerId}">
            <div class="name-list-meta" title="Shared bills">${shared}</div>
            <div class="name-list-person">
              <span class="name-dot" style="background:${color}" aria-hidden="true"></span>
              <span class="name-text">${escapeHtml(rep.name||"Unknown")}</span>
            </div>
          </div>`;
        }).join("")
      : "";
    list.classList.add("visible");
    layout.classList.add("is-bills-partners");
    items.querySelectorAll(".name-list-item[data-partner-idx]").forEach((item)=>{
      const partnerId=item.getAttribute("data-partner-id")||"";
      if(sharedBillsPartnerId && partnerId===sharedBillsPartnerId){
        item.classList.add("is-shared-active");
      }
      item.addEventListener("mouseenter",()=>{
        highlightGraphPartnerEdge(partnerId);
      });
      item.addEventListener("mouseleave",()=>{
        highlightGraphPartnerEdge(sharedBillsPartnerId || null);
      });
      item.addEventListener("click",()=>{
        const idx=Number(item.getAttribute("data-partner-idx"));
        const partner=graphPartnerList[idx];
        const selectedRep=allReps.find((r)=>r.bioguideId===graphSelectedId);
        if(!partner?.rep || !selectedRep) return;
        highlightGraphPartnerEdge(partner.rep.bioguideId);
        void openSharedBillsCard(selectedRep, partner.rep);
      });
    });
    syncRepListHeight();
  }

  function formatSharedBillDate(value){
    const raw=String(value||"").trim();
    if(!raw) return "—";
    const m=raw.match(/^(\d{4})-(\d{2})-(\d{2})/);
    if(m) return `${Number(m[2])}/${Number(m[3])}/${m[1]}`;
    return raw.slice(0, 10);
  }

  function formatSharedBillsPersonLabel(rep){
    const name=String(rep?.name||"Unknown").trim() || "Unknown";
    const state=String(rep?.state||"").trim().toUpperCase();
    return state ? `${name} (${state})` : name;
  }

  function sharedBillSortValue(bill, key){
    if(key==="bill"){
      const type=String(bill?.type||"").toUpperCase();
      const num=Number(bill?.number);
      return [type, Number.isFinite(num) ? num : Number.MAX_SAFE_INTEGER, String(bill?.label||bill?.billId||"")];
    }
    if(key==="sponsor") return String(bill?.sponsor||"").toLowerCase();
    if(key==="cosponsors"){
      const n=Number(bill?.cosponsorCount);
      return Number.isFinite(n) ? n : -1;
    }
    if(key==="introduced") return String(bill?.introduced||"");
    return "";
  }

  function compareSharedBillSortValues(a, b){
    if(Array.isArray(a) && Array.isArray(b)){
      const len=Math.max(a.length, b.length);
      for(let i=0;i<len;i+=1){
        const av=a[i], bv=b[i];
        if(av===bv) continue;
        if(typeof av==="number" && typeof bv==="number") return av-bv;
        return String(av).localeCompare(String(bv), undefined, { numeric:true, sensitivity:"base" });
      }
      return 0;
    }
    if(typeof a==="number" && typeof b==="number") return a-b;
    return String(a).localeCompare(String(b), undefined, { numeric:true, sensitivity:"base" });
  }

  function syncSharedBillsSortHeaders(){
    root.querySelectorAll(".shared-bills-table th.shared-bills-sortable").forEach((th)=>{
      const key=th.getAttribute("data-sort");
      if(key===sharedBillsSort.key){
        th.setAttribute("aria-sort", sharedBillsSort.dir==="desc" ? "descending" : "ascending");
      }else{
        th.setAttribute("aria-sort", "none");
      }
    });
  }

  function sortedSharedBillsRows(rows){
    const list=[...(rows||[])];
    const { key, dir }=sharedBillsSort;
    list.sort((a,b)=>{
      const cmp=compareSharedBillSortValues(
        sharedBillSortValue(a, key),
        sharedBillSortValue(b, key)
      );
      return dir==="desc" ? -cmp : cmp;
    });
    return list;
  }

  function setSharedBillsSort(key){
    if(!key) return;
    if(sharedBillsSort.key===key){
      sharedBillsSort={ key, dir: sharedBillsSort.dir==="asc" ? "desc" : "asc" };
    }else{
      sharedBillsSort={ key, dir: key==="cosponsors" || key==="introduced" ? "desc" : "asc" };
    }
    renderSharedBillsRows(sharedBillsRows);
  }

  function closeSharedBillsCard(){
    sharedBillsPartnerId=null;
    sharedBillsRows=[];
    el("shared-bills-section")?.classList.remove("visible");
    el("name-list-items")?.querySelectorAll(".name-list-item.is-shared-active")
      .forEach((node)=>node.classList.remove("is-shared-active"));
    highlightGraphPartnerEdge(null);
    scheduleNotifyParentHeight();
  }

  function renderSharedBillsRows(bills){
    const body=el("shared-bills-body");
    if(!body) return;
    sharedBillsRows=Array.isArray(bills) ? bills : [];
    syncSharedBillsSortHeaders();
    if(!sharedBillsRows.length){
      body.innerHTML=`<tr><td colspan="5">No shared bills found.</td></tr>`;
      return;
    }
    body.innerHTML=sortedSharedBillsRows(sharedBillsRows).map((bill)=>{
      const label=escapeHtml(bill.label || `${bill.type||""} ${bill.number??""}`.trim() || bill.billId || "—");
      const title=escapeHtml(bill.title || "—");
      const sponsor=escapeHtml(bill.sponsor || "—");
      const count=bill.cosponsorCount==null || bill.cosponsorCount==="" ? "—" : String(bill.cosponsorCount);
      const introduced=escapeHtml(formatSharedBillDate(bill.introduced));
      return `<tr>
        <td class="shared-bills-col-bill">${label}</td>
        <td class="shared-bills-col-title">${title}</td>
        <td class="shared-bills-col-sponsor">${sponsor}</td>
        <td class="shared-bills-col-count">${escapeHtml(count)}</td>
        <td class="shared-bills-col-date">${introduced}</td>
      </tr>`;
    }).join("");
  }

  function formatSharedBillsTitle(count, selectedRep, partnerRep){
    const names=`${formatSharedBillsPersonLabel(selectedRep)} & ${formatSharedBillsPersonLabel(partnerRep)}`;
    if(count==null) return `${names} both support these bills`;
    const n=Number(count);
    const billWord=n===1 ? "bill" : "bills";
    return `${names} both support these ${n} ${billWord}`;
  }

  async function openSharedBillsCard(selectedRep, partnerRep){
    const section=el("shared-bills-section");
    const titleEl=el("shared-bills-title");
    const body=el("shared-bills-body");
    if(!section || !selectedRep?.bioguideId || !partnerRep?.bioguideId) return;

    closeRepCard();
    sharedBillsPartnerId=partnerRep.bioguideId;
    sharedBillsSort={ key:"introduced", dir:"desc" };
    el("name-list-items")?.querySelectorAll(".name-list-item[data-partner-id]").forEach((node)=>{
      node.classList.toggle("is-shared-active", node.getAttribute("data-partner-id")===sharedBillsPartnerId);
    });

    if(titleEl) titleEl.textContent=formatSharedBillsTitle(null, selectedRep, partnerRep);
    if(body) body.innerHTML=`<tr><td colspan="5">Loading shared bills…</td></tr>`;
    syncSharedBillsSortHeaders();
    section.classList.add("visible");
    scheduleNotifyParentHeight();
    requestAnimationFrame(()=>{
      section.scrollIntoView({ behavior:"smooth", block:"nearest" });
    });

    const requestId=++sharedBillsRequestId;
    const congress=getCongress();
    const chamber=getChamber();
    try{
      const params=new URLSearchParams({
        a: selectedRep.bioguideId,
        b: partnerRep.bioguideId,
        congress: String(congress||""),
        chamber: String(chamber||"senate"),
      });
      const res=await fetch(`${REPS_API}/reps/bills/shared?${params}`);
      const data=await res.json().catch(()=>({}));
      if(requestId!==sharedBillsRequestId) return;
      if(!res.ok) throw new Error(data.error || "Failed to load shared bills.");
      const bills=Array.isArray(data.bills) ? data.bills : [];
      renderSharedBillsRows(bills);
      if(titleEl) titleEl.textContent=formatSharedBillsTitle(bills.length, selectedRep, partnerRep);
    }catch(error){
      if(requestId!==sharedBillsRequestId) return;
      renderSharedBillsRows([]);
      if(titleEl) titleEl.textContent=formatSharedBillsTitle(0, selectedRep, partnerRep);
      if(body) body.innerHTML=`<tr><td colspan="5">${escapeHtml(error.message||"Failed to load shared bills.")}</td></tr>`;
    }finally{
      if(requestId===sharedBillsRequestId) scheduleNotifyParentHeight();
    }
  }

  function initSharedBillsCard(){
    root.querySelectorAll(".shared-bills-table th.shared-bills-sortable").forEach((th)=>{
      const activate=()=>setSharedBillsSort(th.getAttribute("data-sort"));
      th.addEventListener("click",(event)=>{
        event.preventDefault();
        activate();
      });
      th.addEventListener("keydown",(event)=>{
        if(event.key!=="Enter" && event.key!==" ") return;
        event.preventDefault();
        activate();
      });
    });
  }

  function highlightGraphPartnerEdge(partnerId){
    const edges=graphEdgesG.selectAll("line.graph-edge");
    if(!partnerId){
      graphEdgesG.classed("has-edge-hover", false);
      edges.classed("is-highlighted", false).classed("is-dimmed", false);
      graphDotsG.selectAll("circle.graph-dot")
        .classed("is-partner-hover", false);
      return;
    }
    graphEdgesG.classed("has-edge-hover", true);
    edges.each(function(){
      const edge=d3.select(this);
      const match=edge.attr("data-partner-id")===partnerId;
      edge.classed("is-highlighted", match).classed("is-dimmed", !match);
    });
    graphDotsG.selectAll("circle.graph-dot").each(function(){
      const dot=d3.select(this);
      dot.classed("is-partner-hover", dot.attr("data-bioguide-id")===partnerId);
    });
  }

  function renderGraphLayer(){
    graphEdgesG.selectAll("*").remove();
    graphDotsG.selectAll("*").remove();
    if(!graphActive() || isZoomed){
      graphG.style("display","none");
      clearBillsPartnerPanel();
      return;
    }
    graphG.style("display",null);
    const pos=graphDotPositions();
    const selected=graphSelectedId ? pos.get(graphSelectedId) : null;
    const partners=selected
      ? (graphNeighbors.get(graphSelectedId)||[])
          .filter((p)=>pos.has(p.id) && p.shared > graphMinShared)
          .sort((a,b)=>{
            if(b.shared!==a.shared) return b.shared-a.shared;
            if(b.w!==a.w) return b.w-a.w;
            const nameA=pos.get(a.id)?.rep?.name||"";
            const nameB=pos.get(b.id)?.rep?.name||"";
            return String(nameA).localeCompare(String(nameB));
          })
          .slice(0, GRAPH_TOP_N)
      : [];
    graphPartnerList=selected ? partners.map((p)=>({ rep:pos.get(p.id).rep, shared:p.shared, w:p.w })) : [];
    const sharedById=new Map(partners.map((p)=>[p.id, p.shared]));
    // When a senator is selected, dim everyone outside their co-sponsor neighborhood.
    const focus=selected
      ? new Set([graphSelectedId, ...partners.map((p)=>p.id)])
      : null;

    graphEdgesG.classed("has-edge-hover", false);
    if(selected){
      partners.forEach((p)=>{
        const s=selected, t=pos.get(p.id);
        graphEdgesG.append("line")
          .attr("class","graph-edge")
          .attr("data-partner-id", p.id)
          .attr("x1",s.x).attr("y1",s.y)
          .attr("x2",t.x).attr("y2",t.y)
          .attr("stroke", partyColor(t.rep.party))
          .attr("stroke-width", 0.75)
          .attr("stroke-linecap","round")
          .attr("opacity",0.7)
          .style("cursor","pointer")
          .on("mouseover",(e)=>{
            highlightGraphPartnerEdge(p.id);
            const listItem=el("name-list-items")?.querySelector(`.name-list-item[data-partner-id="${CSS.escape(p.id)}"]`);
            listItem?.classList.add("is-edge-hover");
            showGraphTip(e, `${s.rep.name} ↔ ${t.rep.name}: ${p.shared} shared bills`);
          })
          .on("mousemove",moveGraphTip)
          .on("mouseout",()=>{
            highlightGraphPartnerEdge(null);
            el("name-list-items")?.querySelectorAll(".name-list-item.is-edge-hover")
              .forEach((node)=>node.classList.remove("is-edge-hover"));
            hideGraphTip();
          });
      });
    }

    // Always draw every senator as a party-colored dot on their state.
    pos.forEach(({ rep, k, x, y }, id)=>{
      const isSel=id===graphSelectedId;
      const inFocus=!focus || focus.has(id);
      graphDotsG.append("circle")
        .attr("class","graph-dot")
        .attr("data-bioguide-id", id)
        .attr("cx",x).attr("cy",y)
        .attr("r", isSel ? 7 : 5.5)
        .attr("fill", partyColor(rep.party))
        .attr("stroke", isSel ? "#e0742f" : "#fff")
        .attr("stroke-width", isSel ? 2.5 : 1.5)
        .attr("opacity", inFocus ? 1 : 0.22)
        .style("cursor","pointer")
        .on("mouseover",(e)=>showGraphTip(e, rep.name||"Unknown"))
        .on("mousemove",moveGraphTip)
        .on("mouseout",hideGraphTip)
        .on("click",(e)=>{
          e.stopPropagation();
          showGraphFor(rep);
        })
        .on("dblclick",(e)=>e.stopPropagation());
      if(selected && !isSel && sharedById.has(id)){
        graphDotsG.append("text")
          .attr("class","graph-dot-label")
          .attr("x",x).attr("y", k%2 ? y+16 : y-9)
          .attr("text-anchor","middle")
          .style("font-size","9.5px").style("font-weight","600")
          .style("fill","#2e2e2e").style("pointer-events","none")
          .style("paint-order","stroke").style("stroke","#ffffff").style("stroke-width","3px").style("stroke-linejoin","round")
          .text(sharedById.get(id));
      }
    });
    syncBillsPartnerPanel();
  }

  function showGraphFor(rep){
    if(!rep?.bioguideId) return;
    if(isZoomed) zoomOut({ keepRankSelects:true });
    // Same node again clears edges; a different node (or first click) shows them.
    if(graphSelectedId===rep.bioguideId){
      graphSelectedId=null;
      syncGraphState();
      closeRepCard();
      closeSharedBillsCard();
      return;
    }
    graphSelectedId=rep.bioguideId;
    syncGraphState();
    closeSharedBillsCard();
    openRepCard(rep, { scroll:false });
  }

  // View dropdown (Members / Bills) next to Party — Bills only for 119th Senate.
  function ensureMapModeControl(){
    if(mapModeBtn) return;
    const viewSelect=el("view-select");
    mapModeBtn=viewSelect || true;
    ensureGraphSlider();
    if(viewSelect){
      viewSelect.addEventListener("change",()=>{
        void applyViewMode(viewSelect.value);
      });
    }
    syncMapModeControl();
  }

  async function applyViewMode(mode){
    if(mode==="bills"){
      if(!graphEligible()){
        const sel=el("view-select");
        if(sel){
          sel.value="members";
          refreshCustomSelect(sel);
        }
        setMapMode("party");
        if(!isMembersSectionOpen()) await openRepTable({ scroll:false });
        return;
      }
      setMapMode("graph");
      if(!isMembersSectionOpen()) await openRepTable({ scroll:false });
      return;
    }
    setMapMode("party");
    if(!isMembersSectionOpen()) await openRepTable({ scroll:false });
  }

  // Cosponsors threshold slider at the top of the map; Bills view only.
  function ensureGraphSlider(){
    if(graphSliderInput) return;
    const host=root.querySelector("#map");
    if(!host) return;
    graphSliderWrap=document.createElement("div");
    graphSliderWrap.className="map-cosponsor-control";
    const label=document.createElement("label");
    label.className="map-cosponsor-label";
    label.htmlFor="map-cosponsor-slider";
    label.textContent="Cosponsors";
    graphSliderInput=document.createElement("input");
    graphSliderInput.type="range";
    graphSliderInput.id="map-cosponsor-slider";
    graphSliderInput.className="map-cosponsor-slider";
    graphSliderInput.min="0";
    graphSliderInput.max="200";
    graphSliderInput.step="1";
    graphSliderInput.value=String(graphMinShared);
    graphSliderInput.setAttribute("aria-valuemin","0");
    graphSliderInput.setAttribute("aria-valuemax","200");
    graphSliderValue=document.createElement("span");
    graphSliderValue.className="map-cosponsor-value";
    graphSliderValue.textContent=String(graphMinShared);
    graphSliderWrap.append(label, graphSliderInput, graphSliderValue);
    host.appendChild(graphSliderWrap);
    const onSlide=()=>{
      graphMinShared=Number(graphSliderInput.value)||0;
      graphSliderValue.textContent=String(graphMinShared);
      graphSliderInput.setAttribute("aria-valuenow", String(graphMinShared));
      renderGraphLayer();
    };
    graphSliderInput.addEventListener("input", onSlide);
    graphSliderInput.addEventListener("change", onSlide);
    addCleanup(()=>graphSliderWrap?.remove());
  }

  function syncMapModeControl(){
    const eligible=graphEligible();
    const billsView=eligible && mapMode==="graph";
    // Cosponsors slider is national Bills-map only — hide it in state zoom.
    const sliderVisible=billsView && !isZoomed;
    const viewSelect=el("view-select");
    if(viewSelect){
      const billsOpt=[...viewSelect.options].find((opt)=>opt.value==="bills");
      if(billsOpt){
        billsOpt.disabled=!eligible;
        billsOpt.hidden=!eligible;
      }
      const nextValue=billsView ? "bills" : "members";
      if(viewSelect.value!==nextValue) viewSelect.value=nextValue;
      if(customSelectRegistry.has("view-select")) refreshCustomSelect(viewSelect);
    }
    if(graphSliderWrap){
      graphSliderWrap.classList.toggle("is-visible", sliderVisible);
      if(sliderVisible){
        graphSliderInput.value=String(graphMinShared);
        graphSliderValue.textContent=String(graphMinShared);
      }
    }
    const bottomBar=root.querySelector(".map-bottom-bar");
    if(bottomBar){
      bottomBar.hidden=!!billsView;
      bottomBar.classList.toggle("is-bills-hidden", !!billsView);
    }
    const filterBar=root.querySelector(".map-filter-bar");
    if(filterBar){
      filterBar.hidden=!!billsView;
      filterBar.classList.toggle("is-bills-hidden", !!billsView);
    }
    const search=el("rep-search");
    if(search){
      search.hidden=!!billsView;
      search.classList.toggle("is-bills-hidden", !!billsView);
      if(billsView){
        const input=el("rep-search-input");
        if(input) input.value="";
        hideRepSearchResults();
      }
    }
    if(billsView){
      closePartyChart();
      closeAgeChart();
      closeGenderChart();
    }
  }

  function syncGraphState(){
    if(!graphEligible()){ mapMode="party"; graphSelectedId=null; }
    syncMapModeControl();
    // Bills mode replaces seat-count badges with senator dots.
    badgeG.style("display", graphActive() ? "none" : null);
    renderGraphLayer();
    syncMapTally();
  }

  function setMapMode(mode){
    mapMode = mode==="graph" && graphEligible() ? "graph" : "party";
    graphSelectedId=null;
    graphPartnerList=[];
    if(mapMode!=="graph"){
      clearBillsPartnerPanel();
      closeSharedBillsCard();
    }
    syncGraphState();
    applyStateFills(true);
  }
  // ---------- end Graph view ----------
  
  Promise.all([
    fetch("https://cdn.jsdelivr.net/npm/us-atlas@3/states-albers-10m.json").then(r=>r.json()),
    populateCongressSelect()
  ]).then(([us])=>{
    geoFeatures = topojsonFeature(us,us.objects.states).features;
    statesG.selectAll("path").data(geoFeatures).join("path")
      .attr("class","state-path")
      .attr("d", flatPath)
      .attr("fill", d=>stateFillColor(d))
      .style("cursor", "pointer")
      .on("mouseover", function(e,d){
        if(isZoomed) return;
        d3.select(this).attr("opacity",0.78);
        showStateHoverTip(e, d);
      })
      .on("mousemove", function(e,d){
        if(isZoomed) return;
        moveStateHoverTip(e);
      })
      .on("wheel", function(e){
        if(isZoomed) return;
        scrollStateHoverTip(e);
      })
      .on("mouseout",  function(e,d){
        if(isZoomed) return;
        d3.select(this).attr("opacity",1);
        hideStateHoverTip();
      })
      .on("click", (e,d)=>{
        hideStateHoverTip(true);
        if(graphActive() && graphSelectedId){ graphSelectedId=null; syncGraphState(); }
        if(!isZoomed){ const a=NAME_TO_ABBR[d.properties.name]; if(a) zoomToState(d,a); }
      });
    renderBadges();
    loadData();
  }).catch(()=>{
    renderBadges();
    loadData();
  });

  function parseHexColor(hex){
    const raw=String(hex||"").trim().replace(/^#/,"");
    if(raw.length===3){
      const r=parseInt(raw[0]+raw[0],16);
      const g=parseInt(raw[1]+raw[1],16);
      const b=parseInt(raw[2]+raw[2],16);
      if([r,g,b].some((n)=>Number.isNaN(n))) return null;
      return { r, g, b };
    }
    if(raw.length===6){
      const r=parseInt(raw.slice(0,2),16);
      const g=parseInt(raw.slice(2,4),16);
      const b=parseInt(raw.slice(4,6),16);
      if([r,g,b].some((n)=>Number.isNaN(n))) return null;
      return { r, g, b };
    }
    return null;
  }

  function rgbToHex({ r, g, b }){
    const toHex=(n)=>Math.max(0, Math.min(255, Math.round(n))).toString(16).padStart(2,"0");
    return `#${toHex(r)}${toHex(g)}${toHex(b)}`;
  }

  /** Weighted-average fill color by party membership counts in each state. */
  function averagePartyColorByState(){
    const tallies=Object.create(null);
    allReps.forEach((rep)=>{
      const abbr=String(rep.state||"").trim().toUpperCase();
      if(!abbr) return;
      const party=String(rep.party||"").trim().replace(/\s+/g," ");
      if(!party || party==="?") return;
      const key=normalizePartyName(party);
      if(!key) return;
      if(!tallies[abbr]) tallies[abbr]=Object.create(null);
      const bucket=tallies[abbr];
      if(!bucket[key]) bucket[key]={ party, count:0 };
      bucket[key].count+=1;
    });

    const colors=Object.create(null);
    Object.keys(tallies).forEach((abbr)=>{
      const entries=Object.values(tallies[abbr]);
      let total=0;
      let r=0, g=0, b=0;
      let mixed=false;
      entries.forEach((entry)=>{
        const rgb=parseHexColor(partyColor(entry.party));
        if(!rgb) return;
        r+=rgb.r*entry.count;
        g+=rgb.g*entry.count;
        b+=rgb.b*entry.count;
        total+=entry.count;
        mixed=true;
      });
      if(!mixed || total<=0) return;
      colors[abbr]=rgbToHex({ r:r/total, g:g/total, b:b/total });
    });
    return colors;
  }

  function stateFillColor(feature, partyColors=null){
    const name=feature?.properties?.name;
    const abbr=NAME_TO_ABBR[name];
    const byState=partyColors||averagePartyColorByState();
    return (abbr && byState[abbr]) || PARTY_COLOR_UNKNOWN;
  }

  function applyStateFills(animate=true){
    if(!geoFeatures||!statesG) return;
    if(graphActive()){
      const pastel=statesG.selectAll("path.state-path").interrupt();
      (animate ? pastel.transition().duration(350) : pastel).attr("fill", d=>pastelFill(d));
      return;
    }
    const partyColors=averagePartyColorByState();
    const sel=statesG.selectAll("path.state-path");
    sel.interrupt();
    if(animate){
      sel.transition().duration(350).attr("fill", d=>stateFillColor(d, partyColors));
    }else{
      sel.attr("fill", d=>stateFillColor(d, partyColors));
    }
  }

  function renderBadges(){
    badgeG.selectAll("*").remove();
    if(!geoFeatures) return;
    geoFeatures.forEach(d=>{
      const abbr=NAME_TO_ABBR[d.properties.name]; if(!abbr) return;
      const count=repCounts[abbr]; if(count==null) return;
      const c=flatPath.centroid(d); if(!c||isNaN(c[0])) return;
      const [ox,oy]=BADGE_OFFSETS[abbr]||[0,0];
      const cx=c[0]+ox, cy=c[1]+oy; const label=String(count);
      const bw=Math.max(label.length*6+8,20), bh=16;
      const g=badgeG.append("g").attr("class","badge-group").on("click",()=>zoomToState(d,abbr));
      g.append("rect").attr("class","rep-badge-bg").attr("x",cx-bw/2).attr("y",cy-bh/2).attr("width",bw).attr("height",bh).attr("rx",5);
      g.append("text").attr("class","rep-badge-text").attr("x",cx).attr("y",cy+1).text(label);
    });
  }
  
  function zoomToState(d, abbr){
    hideStateHoverTip(true);
    hideGraphTip();
    // Mark zoomed before syncing graph so Bills national dots hide and only
    // this state's renderDots() circles remain.
    isZoomed=true;
    zoomedStateAbbr=abbr;
    if(graphSelectedId) graphSelectedId=null;
    if(graphActive()) syncGraphState();
    else syncMapModeControl();
    const [[x0,y0],[x1,y1]]=flatPath.bounds(d);
    const scale=Math.min(9, 0.85/Math.max((x1-x0)/W,(y1-y0)/H));
    const tx=W/2-scale*(x0+x1)/2, ty=H/2-scale*(y0+y1)/2;
    const transform=`translate(${tx},${ty})scale(${scale})`;
    zoomedScale=scale;

    const layout=el("map-layout");
    // Settle layout + final camera while the map is hidden so nothing paints
    // at the wrong size or at the unzoomed transform.
    showZoomedSidePanel(abbr);
    layout.classList.add("is-zoomed", "is-zoom-settling");
    svg.interrupt().style("opacity", 0);
    void el("map-card")?.offsetWidth;
    syncRepListHeight();

    // Lock the SVG to the post-layout pixel width so later scrollbar / card
    // reflows cannot resize the map after it becomes visible.
    const mapHost=el("map");
    const lockedWidth=mapHost?.getBoundingClientRect?.().width||0;
    if(lockedWidth>0) svg.style("width", `${Math.round(lockedWidth)}px`);

    badgeG.interrupt().style("visibility","hidden").style("opacity",0);
    statesG.interrupt().attr("transform", transform);
    dotsG.interrupt().attr("transform", transform);
    statesG.selectAll("path").interrupt()
      .attr("opacity", dd=>NAME_TO_ABBR[dd.properties.name]===abbr?1:0.15)
      .attr("stroke-width", dd=>NAME_TO_ABBR[dd.properties.name]===abbr?0.2:1);

    renderDots(abbr, scale, { skipSidePanel:true });
    syncRepListHeight();

    if(pendingRankRep && pendingRankRep.state===abbr){
      const rep=pendingRankRep;
      const rankSelectId=pendingRankSelectId||null;
      pendingRankRep=null;
      pendingRankSelectId=null;
      openRepCard(rep, { rankSelectId, scroll: false });
    } else if(currentRepsList?.length){
      openRepCard(currentRepsList[0], { scroll: false });
    }

    requestAnimationFrame(()=>{
      requestAnimationFrame(()=>{
        layout.classList.remove("is-zoom-settling");
        svg.style("opacity", 1);
      });
    });
  }

  function refreshZoomedState(abbr){
    if(!abbr || !isZoomed) return;
    zoomedStateAbbr=abbr;
    const scale=zoomedScale||1;

    badgeG.style("visibility","hidden").style("opacity",0);
    el("map-layout").classList.add("is-zoomed");
    statesG.selectAll("path")
      .attr("opacity", dd=>NAME_TO_ABBR[dd.properties.name]===abbr?1:0.15)
      .attr("stroke-width", dd=>NAME_TO_ABBR[dd.properties.name]===abbr?0.2:1);

    showZoomedSidePanel(abbr);
    renderDots(abbr, scale, { skipSidePanel:true });
    syncRepListHeight();
    syncMapTally();

    if(currentRepsList?.length){
      openRepCard(currentRepsList[0], { scroll: false });
    } else {
      closeRepCard();
    }
  }
  
  function zoomOut(options={}){
    isZoomed=false;
    zoomedStateAbbr=null;
    zoomedScale=1;
    const layout=el("map-layout");
    layout.classList.add("is-zoom-settling");
    svg.interrupt().style("opacity", 0);
    dotsG.selectAll("*").remove();
    d3.select(".dot-tooltip").remove();
    el("name-list").classList.remove("visible");
    layout.classList.remove("is-bills-partners");
    closeRepCard();
    if(!options.keepRankSelects) clearRankSelects();
    statesG.interrupt().attr("transform","");
    statesG.selectAll("path").interrupt().attr("opacity",1).attr("stroke-width",1);
    badgeG.interrupt().style("visibility","visible").attr("transform","").style("opacity",1);
    dotsG.interrupt().attr("transform","");
    layout.classList.remove("is-zoomed");
    svg.style("width", "100%");
    syncMapTally();
    if(graphActive()) syncGraphState();
    // Members map view: restore the Members table under the map.
    if(!graphActive()) void openRepTable({ scroll:false });
    syncRepListHeight();
    void el("map-card")?.offsetWidth;
    requestAnimationFrame(()=>{
      requestAnimationFrame(()=>{
        layout.classList.remove("is-zoom-settling");
        svg.style("opacity", 1);
      });
    });
  }
  
  function getRepLikes(rep){
    const totals=voteSummary[rep.bioguideId]||{likes:0,dislikes:0};
    return totals.likes||0;
  }
  
  function getRepDislikes(rep){
    const totals=voteSummary[rep.bioguideId]||{likes:0,dislikes:0};
    return totals.dislikes||0;
  }

  function rankRepsFromVoteSummary(){
    return Object.entries(voteSummary||{}).map(([bioguideId, totals])=>{
      const fromMap=allReps.find((r)=>r.bioguideId===bioguideId);
      return {
        bioguideId,
        name:totals?.name || fromMap?.name || "Unknown",
        state:totals?.state || fromMap?.state || "",
        likes:totals?.likes||0,
        dislikes:totals?.dislikes||0,
      };
    });
  }
  
  function formatRepRankLabel(rep){
    const name=rep.name||"Unknown";
    const state=rep.state||"";
    return state ? `${name} (${state})` : name;
  }
  
  function populateRankSelect(selectId, getCount){
    const sel=el(selectId);
    if(!sel) return;
    const previous=sel.value;
    sel.innerHTML=`<option value="">Select representative</option>`;
  
    const topReps=rankRepsFromVoteSummary()
      .filter(rep=>rep.bioguideId && getCount(rep)>0)
      .sort((a,b)=>{
        const diff=getCount(b)-getCount(a);
        if(diff!==0) return diff;
        return (a.name||"Unknown").localeCompare(b.name||"Unknown",undefined,{sensitivity:"base"});
      })
      .slice(0,20);
  
    topReps.forEach(rep=>{
      const o=document.createElement("option");
      o.value=rep.bioguideId;
      o.textContent=formatRepRankLabel(rep);
      sel.appendChild(o);
    });

    if(previous && [...sel.options].some((o)=>o.value===previous)){
      sel.value=previous;
    }
  
    refreshCustomSelect(sel);
  }
  
  function populateMostLikesSelect(){
    populateRankSelect("most-likes-select", getRepLikes);
  }
  
  function populateMostDislikesSelect(){
    populateRankSelect("most-dislikes-select", getRepDislikes);
  }
  
  function setRankSelectRep(selectId, rep){
    if(!rep?.bioguideId) return;
    const sel=el(selectId);
    const fromSummary=voteSummary[rep.bioguideId];
    const fullRep=rep.name ? rep : (
      allReps.find(r=>r.bioguideId===rep.bioguideId) ||
      {
        bioguideId:rep.bioguideId,
        name:fromSummary?.name || "Unknown",
        state:fromSummary?.state || "",
      }
    );
    const label=formatRepRankLabel(fullRep||rep);
    const existing=[...sel.options].find(o=>o.value===rep.bioguideId);
    if(!existing){
      const o=document.createElement("option");
      o.value=rep.bioguideId;
      o.textContent=label;
      sel.insertBefore(o, sel.options[1]||null);
    } else {
      existing.textContent=label;
    }
    sel.value=rep.bioguideId;
    refreshCustomSelect(sel);
  }
  
  function getOtherRankSelectId(selectId){
    return selectId==="most-likes-select" ? "most-dislikes-select" : "most-likes-select";
  }
  
  function setActiveRankSelect(selectId, rep){
    setRankSelectRep(selectId, rep);
    clearRankSelect(getOtherRankSelectId(selectId));
  }
  
  function clearRankSelect(selectId){
    const sel=el(selectId);
    sel.value="";
    syncCustomSelectTrigger(sel);
  }
  
  function clearRankSelects(){
    clearRankSelect("most-likes-select");
    clearRankSelect("most-dislikes-select");
  }
  
  function chamberToSelectValue(chamber){
    const n=String(chamber||"").toLowerCase();
    if(n.includes("senate")) return "senate";
    if(n.includes("house") || n.includes("representative") || n.includes("delegate")) return "house";
    return null;
  }

  function ensureChamberSelected(chamberValue){
    const sel=el("chamber-select");
    if(!sel || !chamberValue) return;
    sel.value=chamberValue;
    refreshCustomSelect(sel);
  }

  function ensureCongressSelected(congressValue){
    const sel=el("congress-select");
    if(!sel) return;
    const value=String(congressValue);
    if(![...sel.options].some((o)=>String(o.value)===value)){
      const num=Number(value);
      if(!Number.isFinite(num) || num<=0) return;
      const start=1789+(num-1)*2;
      const end=start+2;
      const o=document.createElement("option");
      o.value=value;
      o.textContent=`${ordinal(num)} · ${start}–${end}`;
      const options=[...sel.options];
      const insertBefore=options.find((opt)=>Number(opt.value)<num);
      if(insertBefore) sel.insertBefore(o, insertBefore);
      else sel.appendChild(o);
    }
    sel.value=value;
    refreshCustomSelect(sel);
  }

  function repFromLatestTerm(full, term){
    return {
      bioguideId:full.bioguideId||"",
      name:full.name||"Unknown",
      party:term?.party||"?",
      state:String(term?.state||"").trim().toUpperCase(),
      district:term?.district||"",
      gender:full.gender||"",
      age:term?.age,
      birth:full.birth||"",
      death:full.death||"",
      image:full.image||"",
      url:full.url||"",
      biography:full.biography||full.Bio||full.bio||"",
      networth:full.networth,
      allTerms:full.terms||full.allTerms||[],
    };
  }

  let openRankRequestId=0;

  async function openRepFromRankSelect(bioguideId, rankSelectId){
    const requestId=++openRankRequestId;
    try{
      const res=await fetch(`${REPS_API}/reps/${encodeURIComponent(bioguideId)}`);
      const full=await res.json().catch(()=>({}));
      if(requestId!==openRankRequestId) return;
      if(!res.ok) throw new Error(full.error||"Representative not found.");

      const allTerms=full.terms||[];
      const serviceTerms=allTerms.filter((t)=>
        t && t.state && t.chamber && t.congress!=null && t.congress!==""
      );
      const latest=getLatestTerm(serviceTerms)||getLatestTerm(allTerms);
      if(!latest){
        openRepCard(repRecordToCard(full), { rankSelectId, scroll: false });
        return;
      }

      const chamberValue=chamberToSelectValue(latest.chamber);
      const congressValue=String(latest.congress);
      const stateAbbr=String(latest.state||"").trim().toUpperCase();
      if(!chamberValue || !stateAbbr){
        openRepCard(repRecordToCard(full), { rankSelectId, scroll: false });
        return;
      }

      const prevChamber=getChamber();
      const prevCongress=String(getCongress());
      ensureChamberSelected(chamberValue);
      ensureCongressSelected(congressValue);
      const contextChanged=prevChamber!==chamberValue || prevCongress!==congressValue;

      const repForCard=repFromLatestTerm(full, latest);
      setActiveRankSelect(rankSelectId, repForCard);

      if(isZoomed && (contextChanged || zoomedStateAbbr!==stateAbbr)){
        zoomOut({ keepRankSelects: true });
      }

      // Always reload map data for this chamber/term, then snap state fills
      // before zooming (animated fills get interrupted by zoomToState).
      pendingRankRep=repForCard;
      pendingRankSelectId=rankSelectId;
      await loadData();
      if(requestId!==openRankRequestId) return;
      applyStateFills(false);
      renderBadges();

      const mapRep=allReps.find((r)=>r.bioguideId===bioguideId) || repForCard;
      const zoomRep={ ...mapRep, state: stateAbbr };
      pendingRankRep=zoomRep;
      pendingRankSelectId=rankSelectId;
      setActiveRankSelect(rankSelectId, zoomRep);

      if(isZoomed && zoomedStateAbbr===stateAbbr){
        refreshZoomedState(stateAbbr);
        openRepCard(zoomRep, { rankSelectId, scroll: false });
        pendingRankRep=null;
        pendingRankSelectId=null;
        return;
      }

      const stateFeat=geoFeatures?.find((f)=>NAME_TO_ABBR[f.properties.name]===stateAbbr);
      if(!stateFeat){
        pendingRankRep=null;
        pendingRankSelectId=null;
        openRepCard(zoomRep, { rankSelectId, scroll: false });
        return;
      }
      zoomToState(stateFeat, stateAbbr);
    }catch(error){
      if(requestId!==openRankRequestId) return;
      alert(error.message||"Could not open representative.");
    }
  }
  
  function attachRankSelectHandler(selectId){
    el(selectId).addEventListener("change",(e)=>{
      const bioguideId=e.target.value;
      if(!bioguideId){
        if(isZoomed) zoomOut();
        return;
      }
      openRepFromRankSelect(bioguideId, selectId);
    });
  }
  
  function sortRepsForDisplay(reps){
    return [...reps].sort((a,b)=>
      (a.name||"Unknown").localeCompare(b.name||"Unknown",undefined,{sensitivity:"base"})
    );
  }
  
  let voteSummaryRequestId=0;
  let loadDataRequestId=0;
  let voteSummaryLoaded=false;

  async function loadVoteSummary(){
    const requestId=++voteSummaryRequestId;
    try{
      const res=await fetch(`${REPS_API}/reps/vote/summary`);
      if(!res.ok) return;
      const data=await res.json();
      if(requestId!==voteSummaryRequestId) return;
      voteSummary=data.totals||{};
      voteSummaryLoaded=true;
      populateMostLikesSelect();
      populateMostDislikesSelect();
      if(isMembersSectionOpen() && repTableRows.length) renderRepTableRows(repTableRows);
    }catch(e){}
  }

  function scheduleLoadVoteSummary(){
    if(voteSummaryLoaded){
      populateMostLikesSelect();
      populateMostDislikesSelect();
      return;
    }
    // Wait until after the next paint so the map can render before this request starts.
    requestAnimationFrame(()=>{
      if(voteSummaryLoaded){
        populateMostLikesSelect();
        populateMostDislikesSelect();
        return;
      }
      void loadVoteSummary();
    });
  }

  function partyList(value){
    if(Array.isArray(value)){
      return value.map((p)=>String(p||"").trim().replace(/\s+/g," ")).filter(Boolean);
    }
    const text=String(value||"").trim().replace(/\s+/g," ");
    if(!text) return [];
    return text.split(/\s*,\s*/).map((p)=>p.trim()).filter(Boolean);
  }

  function primaryParty(value){
    const parts=partyList(value);
    return parts.length ? parts[parts.length-1] : "?";
  }

  function formatPartyLabel(value){
    return partyList(value).join(" → ");
  }

  function applyRepData(raw, congress){
    const target=parseInt(congress, 10);
    allReps=[];
    raw.forEach(rep=>{
      const allTerms=rep.allTerms||rep.terms||[];
      (rep.terms||[]).filter(t=>Number(t.congress)===target).forEach(term=>{
        allReps.push({
          bioguideId:rep.bioguideId||"",
          name:rep.name,
          party:primaryParty(term.party),
          parties:partyList(term.party),
          state:term.state,
          gender:rep.gender||"",
          district:term.district,
          age:term.age,
          networth:rep.networth,
          billsSponsored:term.billsSponsored,
          billsCosponsored:term.billsCosponsored,
          birth:rep.birth||"",
          death:rep.death||"",
          image:rep.image||"",
          url:rep.url||"",
          allTerms
        });
      });
    });
    syncRepCountsFromPartyFilter();
    applyStateFills(true);
    syncGraphState();
  }

  function repMatchesPartyFilter(rep, partyKey){
    if(!partyKey) return true;
    const parties=Array.isArray(rep.parties) && rep.parties.length
      ? rep.parties
      : [rep.party];
    return parties.some((p)=>normalizePartyName(p)===partyKey);
  }

  function syncRepCountsFromPartyFilter(){
    const counts={};
    if(selectedMapPartyKey){
      // Seed every represented state at 0 so badges update even when a party has none there.
      allReps.forEach((r)=>{ if(r.state) counts[r.state]=0; });
    }
    allReps.forEach((r)=>{
      if(!r.state) return;
      if(!repMatchesPartyFilter(r, selectedMapPartyKey)) return;
      counts[r.state]=(counts[r.state]||0)+1;
    });
    if(Object.keys(counts).length>0){
      repCounts=counts;
    }else{
      repCounts=getChamber()==="senate"?STATIC_SENATE:STATIC_HOUSE;
    }
    renderBadges();
  }

  async function loadData(){
    const requestId=++loadDataRequestId;
    const chamber=getChamber(), congress=getCongress();
    selectedMapPartyKey=null;
    selectedMapPartyLabel="All";
    mapPartyTallyExpanded=false;
    showSpinner(true);
    try{
      const res=await fetch(`${REPS_API}/reps/map?congress=${congress}&chamber=${chamber}`);
      if(requestId!==loadDataRequestId) return;
      if(!res.ok) throw new Error();
      const data=await res.json();
      if(requestId!==loadDataRequestId) return;
      if(String(getCongress())!==String(congress) || getChamber()!==chamber) return;
      const raw=Array.isArray(data)?data:(data.data||[]);
      mapSeatsHouse=data.seatsHouse ?? null;
      mapSeatsSenate=data.seatsSenate ?? null;
      mapMembersHouse=data.membersHouse ?? null;
      mapMembersSenate=data.membersSenate ?? null;
      mapPartyHouse=Array.isArray(data.partyHouse) ? data.partyHouse : [];
      mapPartySenate=Array.isArray(data.partySenate) ? data.partySenate : [];
      applyRepData(raw, congress);
      syncMapTally();
      if(isMembersSectionOpen()) await loadRepTableForCongress(congress);
      scheduleLoadVoteSummary();
    }catch{
      if(requestId!==loadDataRequestId) return;
      mapSeatsHouse=null;
      mapSeatsSenate=null;
      mapMembersHouse=null;
      mapMembersSenate=null;
      mapPartyHouse=[];
      mapPartySenate=[];
      allReps=[];
      repCounts=getChamber()==="senate"?STATIC_SENATE:STATIC_HOUSE;
      renderBadges();
      applyStateFills(true);
      syncGraphState();
      syncMapTally();
      if(isMembersSectionOpen()) await loadRepTableForCongress(congress);
      scheduleLoadVoteSummary();
    }finally{
      if(requestId===loadDataRequestId){
        showSpinner(false);
        scheduleNotifyParentHeight();
      }
    }
  }
  
  function hashUnit(seed){
    let h=2166136261;
    const s=String(seed||"");
    for(let i=0;i<s.length;i++){
      h^=s.charCodeAt(i);
      h=Math.imul(h,16777619);
    }
    return ((h>>>0)%10000)/10000;
  }

  function clampPointToState(abbr, pt){
    if(!pt) return pt;
    const sf=geoFeatures?.find(f=>NAME_TO_ABBR[f.properties.name]===abbr);
    if(!sf) return pt;
    const [[bx0,by0],[bx1,by1]]=flatPath.bounds(sf);
    return [
      Math.max(bx0+6, Math.min(bx1-6, pt[0])),
      Math.max(by0+6, Math.min(by1-6, pt[1])),
    ];
  }

  function houseDotNearCentroid(abbr, rep, idx){
    const sf=geoFeatures?.find(f=>NAME_TO_ABBR[f.properties.name]===abbr);
    if(!sf) return null;
    const [cx,cy]=flatPath.centroid(sf);
    if(!cx||!cy||Number.isNaN(cx)||Number.isNaN(cy)) return null;
    const [[bx0,by0],[bx1,by1]]=flatPath.bounds(sf);
    const stateW=bx1-bx0, stateH=by1-by0;
    const radius=Math.min(stateW,stateH)*0.12;
    const u1=hashUnit(`${rep.bioguideId||""}|${abbr}|${rep.district??""}|a`);
    const u2=hashUnit(`${rep.bioguideId||""}|${abbr}|${idx}|b`);
    const angle=u1*Math.PI*2;
    const dist=Math.sqrt(u2)*radius;
    return clampPointToState(abbr, [
      cx+Math.cos(angle)*dist,
      cy+Math.sin(angle)*dist,
    ]);
  }

  /** Spread overlapping dots on a small ring around their shared center. */
  function fanOutOverlappingPlacements(placements, abbr, scale, dotR){
    const groups=new Map();
    placements.forEach((p, i)=>{
      if(!p.pt) return;
      const list=groups.get(p.groupKey);
      if(list) list.push(i);
      else groups.set(p.groupKey, [i]);
    });

    // Keep clustered near the shared point; ring radius clears ~1.35× dot radius so edges don't touch.
    const ringR=Math.max(dotR*1.35, 9 / Math.max(scale, 0.25));
    groups.forEach((indices, groupKey)=>{
      if(indices.length<2) return;
      indices.sort((a, b)=>{
        const idA=String(placements[a].rep.bioguideId||"");
        const idB=String(placements[b].rep.bioguideId||"");
        return idA.localeCompare(idB) || a-b;
      });
      const cx=placements[indices[0]].pt[0];
      const cy=placements[indices[0]].pt[1];
      const n=indices.length;
      const start=hashUnit(groupKey)*Math.PI*2;
      indices.forEach((pi, i)=>{
        const ang=start+(2*Math.PI*i)/n;
        placements[pi].pt=clampPointToState(abbr, [
          cx+Math.cos(ang)*ringR,
          cy+Math.sin(ang)*ringR,
        ]);
      });
    });
  }

  function clearMapTally(tally){
    if(!tally) return;
    tally.innerHTML="";
    tally.hidden=true;
    tally.classList.remove("is-collapsible","is-collapsed");
  }

  function ensureTallyToggleHandler(tally){
    if(!tally || tally.dataset.toggleBound==="1") return;
    tally.dataset.toggleBound="1";
    tally.addEventListener("click",(event)=>{
      event.stopPropagation();
      if(!tally.classList.contains("is-collapsible")) return;
      const row=event.target.closest(".state-party-tally-row");
      if(row && tally.contains(row)){
        event.preventDefault();
        const key=(row.getAttribute("data-party-key")||"").trim();
        const label=(row.getAttribute("data-party-label")||"").trim() || "All";
        selectedMapPartyKey=key || null;
        selectedMapPartyLabel=label;
        mapPartyTallyExpanded=false;
        syncMapTally(isZoomed && zoomedStateAbbr
          ? allReps.filter((r)=>r.state===zoomedStateAbbr)
          : undefined);
        syncRepCountsFromPartyFilter();
        if(isMembersSectionOpen()) loadRepTableForCongress(getCongress());
        return;
      }
      const btn=event.target.closest(".state-party-tally-toggle");
      if(!btn) return;
      event.preventDefault();
      mapPartyTallyExpanded=!mapPartyTallyExpanded;
      tally.classList.toggle("is-collapsed", !mapPartyTallyExpanded);
      btn.setAttribute("aria-expanded", mapPartyTallyExpanded ? "true" : "false");
    });
  }

  function measurePartyTallyWidth(tally){
    if(!tally || tally.hidden) return;
    const sizer=tally.querySelector(".state-party-tally-sizer");
    const toggle=tally.querySelector(".state-party-tally-toggle");
    if(!sizer || !toggle) return;

    const prevCssText=sizer.style.cssText;
    sizer.style.cssText=[
      "position:absolute",
      "left:-99999px",
      "top:0",
      "height:auto",
      "max-height:none",
      "overflow:visible",
      "visibility:hidden",
      "display:flex",
      "flex-direction:column",
      "align-items:stretch",
      "gap:4px",
      "padding:0 10px",
      "margin:0",
      "border:0",
      "pointer-events:none",
      "box-sizing:border-box",
      "white-space:nowrap",
    ].join(";");

    let contentWidth=0;
    sizer.querySelectorAll(".state-party-tally-row").forEach((row)=>{
      contentWidth=Math.max(contentWidth, row.getBoundingClientRect().width||row.scrollWidth||0);
    });
    const toggleWidth=Math.max(toggle.scrollWidth||0, toggle.getBoundingClientRect().width||0);
    sizer.style.cssText=prevCssText;

    const measured=Math.ceil(Math.max(toggleWidth, contentWidth+20));
    if(measured>48){
      tally.style.width=`${measured}px`;
      tally.style.maxWidth=`${measured}px`;
    }
  }

  function fillMapTally(tally, rows, {
    allowZero=false,
    collapsible=false,
  }={}){
    if(!tally) return;
    const normalized=(rows||[])
      .map((row)=>({
        name:String(row?.name||row?.party||"").trim().replace(/\s+/g," "),
        key:normalizePartyName(row?.name||row?.party||""),
        count:Number(row?.count),
        color:row?.color || partyColor(row?.party||row?.name),
      }))
      .filter((row)=>row.name && row.key && Number.isFinite(row.count) && (allowZero ? row.count>=0 : row.count>0))
      .sort((a,b)=>{
        if(b.count!==a.count) return b.count-a.count;
        return String(a.name).localeCompare(String(b.name));
      });
    if(!normalized.length){
      clearMapTally(tally);
      return;
    }
    // Keep a selected party visible when zoomed into a state that has none of them.
    if(selectedMapPartyKey && !normalized.some((row)=>row.key===selectedMapPartyKey)){
      normalized.push({
        name:selectedMapPartyLabel || selectedMapPartyKey,
        key:selectedMapPartyKey,
        count:0,
        color:partyColor(selectedMapPartyLabel || selectedMapPartyKey),
      });
    }
    const totalCount=normalized.reduce((sum, row)=>sum+row.count, 0);
    const optionRows=[
      {
        name:"All",
        key:"",
        count:totalCount,
        color:"transparent",
        isAll:true,
      },
      ...normalized,
    ];
    const bodyHtml=optionRows.map((row)=>{
      const isSelected=row.isAll
        ? !selectedMapPartyKey
        : row.key===selectedMapPartyKey;
      return `
      <div class="state-party-tally-row${isSelected ? " is-selected" : ""}" role="option" aria-selected="${isSelected ? "true" : "false"}" data-party-key="${escapeHtml(row.key)}" data-party-label="${escapeHtml(row.name)}" tabindex="0">
        <span class="state-party-tally-count">${row.count}</span>
        <span class="state-party-tally-dot${row.isAll ? " is-all" : ""}"${row.isAll ? "" : ` style="background:${escapeHtml(row.color)}"`}></span>
        <span class="state-party-tally-name">${escapeHtml(row.name)}</span>
      </div>`;
    }).join("");
    if(collapsible){
      const expanded=!!mapPartyTallyExpanded;
      tally.classList.add("is-collapsible");
      tally.classList.toggle("is-collapsed", !expanded);
      tally.style.width="";
      tally.style.maxWidth="";
      tally.innerHTML=`
        <button type="button" class="state-party-tally-toggle" id="state-party-tally-toggle" aria-expanded="${expanded ? "true" : "false"}" aria-haspopup="listbox">
          <span class="state-party-tally-toggle-label">${escapeHtml(selectedMapPartyLabel||"All")}</span>
          <span class="state-party-tally-toggle-chevron" aria-hidden="true"></span>
        </button>
        <div class="state-party-tally-sizer" aria-hidden="true">${bodyHtml}</div>
        <div class="state-party-tally-body" role="listbox">${bodyHtml}</div>
      `;
      ensureTallyToggleHandler(tally);
      tally.hidden=false;
      measurePartyTallyWidth(tally);
    }else{
      tally.classList.remove("is-collapsible","is-collapsed");
      tally.innerHTML=bodyHtml;
      tally.hidden=false;
    }
  }

  function partyRowsFromReps(reps){
    const counts=Object.create(null);
    (reps||[]).forEach((rep)=>{
      const party=String(rep.party||"").trim().replace(/\s+/g," ");
      if(!party || party==="?") return;
      const key=normalizePartyName(party);
      if(!key) return;
      if(!counts[key]) counts[key]={ name:party, count:0, color:partyColor(party) };
      counts[key].count+=1;
    });
    return Object.values(counts);
  }

  function syncMapSeatsTally(){
    const host=el("map-seats-tally");
    if(!host) return;
    const chamber=getChamber();
    const seats=seatsForChamber(chamber);
    if(isZoomed || seats==null || seats===""){
      host.hidden=true;
      host.textContent="";
      return;
    }
    host.hidden=false;
    host.textContent=`${chamber==="senate" ? "Senate" : "House"}: ${seats} seats`;
  }

  function syncMapTally(stateReps){
    syncMapSeatsTally();
    let rows;
    if(isZoomed && zoomedStateAbbr){
      const reps=stateReps || allReps.filter((r)=>r.state===zoomedStateAbbr);
      rows=partyRowsFromReps(reps);
    }else{
      // Bills mode keeps the standard Party dropdown (no senator name / co-sponsor count).
      const partyRows=getChamber()==="senate" ? mapPartySenate : mapPartyHouse;
      rows=(partyRows||[]).map((row)=>({
        name:row.party,
        count:row.count,
        color:partyColor(row.party),
      }));
    }
    fillMapTally(el("state-party-tally"), rows, { collapsible:true });
  }

  function renderStatePartyTally(reps){
    syncMapTally(reps);
  }

  function showZoomedSidePanel(abbr){
    const chamber=getChamber();
    const reps=sortRepsForDisplay(allReps.filter(r=>r.state===abbr));
    currentRepsList=reps;
    el("name-list-title").textContent=chamber==="senate"?"Senators":"Representatives";
    el("name-list-items").innerHTML=reps.map((rep,i)=>{
      const p=rep.party||"?";
      const color=partyColor(p);
      return `<div class="name-list-item" data-idx="${i}">
        <div class="name-dot" style="background:${color}"></div>
        <div class="name-text">${rep.name||"Unknown"}</div>
      </div>`;
    }).join("");
    el("name-list").classList.add("visible");
    renderStatePartyTally(reps);
    const tally=el("state-party-tally");
    if(tally) measurePartyTallyWidth(tally);
    root.querySelectorAll("#name-list-items .name-list-item").forEach((item)=>{
      const idx=item.getAttribute("data-idx");
      item.addEventListener("click",()=>openRepCard(currentRepsList[Number(idx)], { scroll: false }));
      item.addEventListener("mouseenter",()=>{
        highlightRepDot(idx,true);
        const rep=currentRepsList[Number(idx)];
        if(!rep) return;
        if(currentRep?.bioguideId && rep.bioguideId && currentRep.bioguideId===rep.bioguideId) return;
        openRepCard(rep, { scroll: false });
      });
      item.addEventListener("mouseleave",()=>highlightRepDot(idx,false));
    });
    return reps;
  }

  function renderDots(abbr, scale, options={}){
    dotsG.selectAll("*").remove();
    const chamber=getChamber();
    const reps=options.skipSidePanel
      ? (currentRepsList||[])
      : showZoomedSidePanel(abbr);
    const r = 8 / scale;
  
    // Senate: start all dots on the state centroid; fan-out below keeps them close without overlap.
    let senateCentroid=null;
    if(chamber==="senate"){
      const stateFeat=geoFeatures.find(f=>NAME_TO_ABBR[f.properties.name]===abbr);
      if(stateFeat){
        const [cx,cy]=flatPath.centroid(stateFeat);
        if(cx!=null && cy!=null && !Number.isNaN(cx) && !Number.isNaN(cy)){
          senateCentroid=[cx, cy];
        }
      }
    }

    const placements=reps.map((rep,idx)=>{
      let directPx=null, latLng=null, groupKey=`solo:${idx}`;
      if(chamber==="senate"){
        directPx=senateCentroid ? [...senateCentroid] : null;
        groupKey=`senate:${abbr}`;
      } else {
        const hasDistrict=rep.district!==undefined&&rep.district!==null&&rep.district!=="";
        const districtKey=hasDistrict ? `${abbr}-${rep.district}` : "";
        if(hasDistrict && DISTRICTS[districtKey]){
          latLng=DISTRICTS[districtKey];
          groupKey=`district:${districtKey}`;
        } else {
          // Missing district on the term (or unknown state-district key):
          // cluster near the state centroid with stable random noise.
          directPx=houseDotNearCentroid(abbr, rep, idx);
          const px=directPx||[0,0];
          groupKey=`near:${Math.round(px[0])},${Math.round(px[1])}`;
        }
      }

      let pt=directPx||(latLng?projection([latLng[1],latLng[0]]):null);
      if(pt) pt=clampPointToState(abbr, pt);
      return { rep, idx, pt, groupKey };
    });

    fanOutOverlappingPlacements(placements, abbr, scale, r);

    placements.forEach(({rep, idx, pt})=>{
      if(!pt) return;
  
      const color=partyColor(rep.party);
      dotsG.append("circle")
        .attr("class","rep-dot")
        .attr("data-idx", idx)
        .attr("data-base-r", r)
        .attr("cx",pt[0]).attr("cy",pt[1])
        .attr("r",r)
        .attr("fill",color)
        .attr("stroke","#fff")
        .attr("stroke-width",Math.max(0.5,1.5/scale))
        .on("mouseover",function(e){
          highlightRepDot(idx, true);
          d3.select("body").append("div").attr("class","dot-tooltip")
            .text(rep.name||"Unknown")
            .style("left",(e.clientX+12)+"px")
            .style("top",(e.clientY-32)+"px");
        })
        .on("mousemove",function(e){
          d3.select(".dot-tooltip").style("left",(e.clientX+12)+"px").style("top",(e.clientY-32)+"px");
        })
        .on("mouseout",function(){
          highlightRepDot(idx, false);
          d3.select(".dot-tooltip").remove();
        })
        .on("click",()=>{
          if(graphActive()){ d3.select(".dot-tooltip").remove(); showGraphFor(rep); return; }
          openRepCard(rep, { scroll: false });
        })
        .on("dblclick", (e)=> e.stopPropagation());
    });
    if(!options.skipSidePanel){
      requestAnimationFrame(() => {
        requestAnimationFrame(syncRepListHeight);
      });
    }
  }
  
  function highlightRepDot(idx, active){
    dotsG.selectAll("circle.rep-dot").each(function(){
      const dot=d3.select(this);
      if (dot.attr("data-idx") !== String(idx)) return;
      const baseR=Number(dot.attr("data-base-r"));
      dot.attr("r", active ? baseR * 3 : baseR);
    });
  }
  
  let currentRep=null, aiHistory=[];
  
  function getUserUID(){
    const user=options.getUser?.();
    if(user?.uid) return user.uid;
    return localStorage.getItem("userUID") || "";
  }
  
  function getUserName(){
    const user=options.getUser?.();
    if(user?.name) return user.name;
    return localStorage.getItem("userFullname") || "Anonymous";
  }
  
  const REP_DEFAULT_AVATAR="data:image/svg+xml,"+encodeURIComponent(
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40"><circle cx="20" cy="20" r="20" fill="#e8e4de"/><circle cx="20" cy="16" r="7" fill="#b8b2a8"/><path d="M6 36c2.5-8 7.5-12 14-12s11.5 4 14 12" fill="#b8b2a8"/></svg>'
  );
  const repCommentAvatarCache={};
  
  function getUserAvatarUrl(authorId){
    if(!authorId) return REP_DEFAULT_AVATAR;
    if(repCommentAvatarCache[authorId]) return repCommentAvatarCache[authorId];
    const currentUid=getUserUID();
    if(authorId===currentUid){
      const user=options.getUser?.();
      if(user?.avatarUrl) return user.avatarUrl;
      const cached=localStorage.getItem("userAvatarURL");
      if(cached) return cached;
    }
    return REP_DEFAULT_AVATAR;
  }
  
  function repCommentAvatarHtml(authorId){
    const src=escapeHtml(getUserAvatarUrl(authorId));
    const authorAttr=authorId?` data-author-id="${escapeHtml(authorId)}"`:"";
    return `<img class="rep-comment-avatar" src="${src}" alt="" loading="lazy"${authorAttr} data-default-avatar="1">`;
  }
  
  function applyCommentAvatars(){
    root.querySelectorAll(".rep-comment-avatar[data-author-id]").forEach((img)=>{
      const authorId=img.getAttribute("data-author-id");
      const url=authorId && repCommentAvatarCache[authorId];
      if(url) img.src=url;
    });
    const composeAvatar=el("rep-comment-compose-avatar");
    const uid=getUserUID();
    if(composeAvatar && uid){
      const user=options.getUser?.();
      const url=repCommentAvatarCache[uid] || user?.avatarUrl || localStorage.getItem("userAvatarURL");
      if(url){
        composeAvatar.hidden=false;
        composeAvatar.src=url;
        composeAvatar.onerror=function(){
          this.onerror=null;
          this.src=REP_DEFAULT_AVATAR;
        };
      }
    }
  }
  
  function requestCommentAvatars(){
    const authorIds=new Set();
    repCommentsState.comments.forEach((comment)=>{
      if(comment.author_id) authorIds.add(comment.author_id);
    });
    const uid=getUserUID();
    if(uid) authorIds.add(uid);
    const missing=[...authorIds].filter((id)=>!repCommentAvatarCache[id]);
    if(missing.length===0){
      applyCommentAvatars();
      return;
    }
    const fetchAvatars=options.fetchAvatars;
    if(!fetchAvatars){
      applyCommentAvatars();
      return;
    }
    fetchAvatars(missing).then((avatars)=>{
      if(!avatars) return;
      Object.entries(avatars).forEach(([authorId, url])=>{
        if(authorId && url) repCommentAvatarCache[authorId]=url;
      });
      applyCommentAvatars();
    }).catch(()=>{
      applyCommentAvatars();
    });
  }
  
  function isLoggedIn(){
    return !!getUserUID();
  }

  function isToxicityAdmin(){
    const email=(options.getUser?.()?.email || "").trim().toLowerCase();
    return email === TOXICITY_ADMIN_EMAIL;
  }

  function findRepCommentById(commentId){
    return repCommentsState.comments.find((comment)=>comment.comment_id===commentId) || null;
  }

  async function showRepCommentToxicity(commentId){
    const comment=findRepCommentById(commentId);
    if(!comment?.text) return;
    if(typeof options.checkCommentToxicity !== "function") return;
    const result=await options.checkCommentToxicity(comment.text);
    if(result?.error){
      throw new Error("Toxicity check is unavailable right now. Please try again later.");
    }
    options.onToxicityInspect?.({
      toxicity: result.toxicity,
      labels: result.labels || [],
      inspectMode: true,
    });
  }
  
  function updateRepCommentAuthUi(){
    const loggedIn=isLoggedIn();
    const input=el("rep-comment-input");
    const submit=el("rep-comment-submit");
    const composeAvatar=el("rep-comment-compose-avatar");
    if(!input || !submit) return;
    input.readOnly=!loggedIn;
    input.placeholder=loggedIn
      ? "Share your thoughts about this representative..."
      : "Log in to share your thoughts about this representative...";
    if(composeAvatar){
      if(loggedIn){
        composeAvatar.hidden=false;
        composeAvatar.src=getUserAvatarUrl(getUserUID());
        composeAvatar.onerror=function(){
          this.onerror=null;
          this.src=REP_DEFAULT_AVATAR;
        };
      }else{
        composeAvatar.hidden=true;
        composeAvatar.removeAttribute("src");
      }
    }
    requestCommentAvatars();
  }
  
  function requireCommentLogin(){
    if(isLoggedIn()) return true;
    requestLogin();
    return false;
  }
  
  function escapeHtml(text){
    return String(text || "")
      .replace(/&/g,"&amp;")
      .replace(/</g,"&lt;")
      .replace(/>/g,"&gt;")
      .replace(/"/g,"&quot;")
      .replace(/'/g,"&#39;");
  }
  
  function formatCommentDate(dateStr){
    if(!dateStr) return "";
    const date=new Date(dateStr);
    if(Number.isNaN(date.getTime())) return dateStr;
    return date.toLocaleString(undefined,{ month:"short", day:"numeric", year:"numeric", hour:"numeric", minute:"2-digit" });
  }
  
  let repCommentsState={ comments:[], interactions:{}, replies:{} };
  
  function groupRepComments(comments){
    const top=[];
    const replies={};
    comments.forEach((comment)=>{
      if(comment.parent_id){
        replies[comment.parent_id]=replies[comment.parent_id]||[];
        replies[comment.parent_id].push(comment);
      }else{
        top.push(comment);
      }
    });
    top.sort((a,b)=>String(b.date||"").localeCompare(String(a.date||"")));
    Object.values(replies).forEach((items)=>items.sort((a,b)=>String(a.date||"").localeCompare(String(b.date||""))));
    return { top, replies };
  }
  
  function renderRepCommentItem(comment, isReply=false){
    const uid=getUserUID();
    const action=repCommentsState.interactions[comment.comment_id]||null;
    const canDelete=uid && comment.author_id===uid;
    const ups=comment.ups ?? 0;
    const downs=comment.downs ?? 0;
    const toxicityBtn=isToxicityAdmin()
      ? `<button type="button" class="rep-comment-action link toxicity-check" data-comment-id="${comment.comment_id}">Toxicity</button>`
      : "";
    const replyBlock=isReply?"":`
      <div class="rep-comment-reply-compose" id="reply-compose-${comment.comment_id}">
        <textarea id="reply-input-${comment.comment_id}" placeholder="Write a reply..."></textarea>
        <button type="button" class="rep-comments-submit reply-submit" data-comment-id="${comment.comment_id}">Post reply</button>
      </div>`;
    return `
      <div class="rep-comment-item${isReply?" rep-comment-reply":""}" data-comment-id="${comment.comment_id}">
        ${repCommentAvatarHtml(comment.author_id)}
        <div class="rep-comment-content">
          <div class="rep-comment-meta">
            <span class="rep-comment-author">${escapeHtml(comment.author_name || "Anonymous")}</span>
            <span class="rep-comment-date">${escapeHtml(formatCommentDate(comment.date))}</span>
          </div>
          <div class="rep-comment-text">${escapeHtml(comment.text)}</div>
          <div class="rep-comment-actions">
            <button type="button" class="rep-comment-action up${action==="up"?" active up":""}" data-action="up" data-comment-id="${comment.comment_id}">▲ ${ups}</button>
            <button type="button" class="rep-comment-action down${action==="down"?" active down":""}" data-action="down" data-comment-id="${comment.comment_id}">▼ ${downs}</button>
            ${isReply?"":`<button type="button" class="rep-comment-action link reply-toggle" data-comment-id="${comment.comment_id}">Reply</button>`}
            ${toxicityBtn}
            ${canDelete?`<button type="button" class="rep-comment-action link delete-comment" data-comment-id="${comment.comment_id}">Delete</button>`:""}
          </div>
          ${replyBlock}
        </div>
      </div>`;
  }
  
  function renderRepComments(){
    const listEl=el("rep-comments-list");
    const countEl=el("rep-comments-count");
    const { top, replies }=groupRepComments(repCommentsState.comments);
    repCommentsState.replies=replies;
    countEl.textContent=`${repCommentsState.comments.length} comment${repCommentsState.comments.length===1?"":"s"}`;
  
    if(top.length===0){
      listEl.innerHTML=`<div class="rep-comments-empty">No comments yet. Be the first to share your thoughts.</div>`;
      requestCommentAvatars();
      scheduleNotifyParentHeight();
      return;
    }
  
    listEl.innerHTML=top.map((comment)=>{
      const replyItems=(replies[comment.comment_id]||[]).map((reply)=>renderRepCommentItem(reply,true)).join("");
      return `
        <div class="rep-comment-thread" data-comment-id="${comment.comment_id}">
          ${renderRepCommentItem(comment,false)}
          ${replyItems?`<div class="rep-comment-replies">${replyItems}</div>`:""}
        </div>`;
    }).join("");
    requestCommentAvatars();
    scheduleNotifyParentHeight();
  }
  
  async function loadRepComments(bioguideId){
    repCommentsState={ comments:[], interactions:{}, replies:{} };
    el("rep-comment-input").value="";
    updateRepCommentAuthUi();
    renderRepComments();
    if(!bioguideId) return;
  
    const params=new URLSearchParams({ bioguideId });
    const uid=getUserUID();
    if(uid) params.set("uid", uid);
  
    try{
      const res=await fetch(`${REPS_API}/reps/comments?${params}`);
      if(!res.ok) throw new Error("Failed to load comments");
      const data=await res.json();
      repCommentsState.comments=data.comments||[];
      repCommentsState.interactions=data.interactions||{};
      renderRepComments();
    }catch(e){
      el("rep-comments-list").innerHTML=
        `<div class="rep-comments-empty">Could not load comments.</div>`;
      scheduleNotifyParentHeight();
    }
  }
  
  async function postRepComment(text, parentId=null){
    if(!requireCommentLogin()) return false;
    const uid=getUserUID();
    if(!currentRep?.bioguideId) return false;
    const trimmed=String(text||"").trim();
    if(!trimmed) return false;
    if(trimmed.length>1000){
      alert("Please limit comments to 1000 characters.");
      return false;
    }

    if(typeof options.checkCommentToxicity === "function"){
      const toxicityResult=await options.checkCommentToxicity(trimmed);
      if(toxicityResult?.blocked){
        options.onToxicityBlocked?.({
          toxicity:toxicityResult.toxicity,
          labels:toxicityResult.labels || [],
        });
        return false;
      }
    }
  
    const res=await fetch(`${REPS_API}/reps/comments`,{
      method:"POST",
      headers:{"Content-Type":"application/json"},
      body:JSON.stringify({
        uid,
        bioguideId:currentRep.bioguideId,
        text:trimmed,
        authorName:getUserName(),
        parentId
      })
    });
    if(!res.ok){
      const err=await res.json().catch(()=>({}));
      throw new Error(err.error || "Failed to post comment");
    }
    const data=await res.json();
    await loadRepComments(currentRep.bioguideId);
    return true;
  }
  
  async function deleteRepComment(commentId){
    const uid=getUserUID();
    if(!uid || !currentRep?.bioguideId) return;
    if(!window.confirm("Delete this comment?")) return;
  
    const res=await fetch(`${REPS_API}/reps/comments/delete`,{
      method:"POST",
      headers:{"Content-Type":"application/json"},
      body:JSON.stringify({
        uid,
        bioguideId:currentRep.bioguideId,
        commentId
      })
    });
    if(!res.ok){
      const err=await res.json().catch(()=>({}));
      alert(err.error || "Failed to delete comment");
      return;
    }
    await loadRepComments(currentRep.bioguideId);
  }
  
  async function interactRepComment(commentId, action){
    if(!requireCommentLogin()) return;
    const uid=getUserUID();
    if(!currentRep?.bioguideId) return;
  
    const res=await fetch(`${REPS_API}/reps/comments/interact`,{
      method:"POST",
      headers:{"Content-Type":"application/json"},
      body:JSON.stringify({
        uid,
        bioguideId:currentRep.bioguideId,
        commentId,
        action
      })
    });
    if(!res.ok){
      const err=await res.json().catch(()=>({}));
      alert(err.error || "Failed to update vote");
      return;
    }
    await loadRepComments(currentRep.bioguideId);
  }
  
  el("rep-comment-submit").addEventListener("click", async ()=>{
    if(!requireCommentLogin()) return;
    const input=el("rep-comment-input");
    const btn=el("rep-comment-submit");
    btn.disabled=true;
    try{
      const ok=await postRepComment(input.value);
      if(ok) input.value="";
    }catch(e){
      alert(e.message);
    }finally{
      btn.disabled=false;
    }
  });
  
  el("rep-comments-list").addEventListener("click", async (event)=>{
    const target=event.target.closest("button");
    if(!target) return;
  
    if(target.classList.contains("reply-toggle")){
      if(!requireCommentLogin()) return;
      const compose=el(`reply-compose-${target.dataset.commentId}`);
      compose?.classList.toggle("open");
      scheduleNotifyParentHeight();
      return;
    }

    if(target.classList.contains("toxicity-check")){
      target.disabled=true;
      try{
        await showRepCommentToxicity(target.dataset.commentId);
      }catch(e){
        alert(e.message || "Could not load toxicity scores.");
      }finally{
        target.disabled=false;
      }
      return;
    }
  
    if(target.classList.contains("reply-submit")){
      const commentId=target.dataset.commentId;
      const input=el(`reply-input-${commentId}`);
      target.disabled=true;
      try{
        const ok=await postRepComment(input?.value || "", commentId);
        if(ok){
          input.value="";
          el(`reply-compose-${commentId}`)?.classList.remove("open");
        }
      }catch(e){
        alert(e.message);
      }finally{
        target.disabled=false;
      }
      return;
    }
  
    if(target.classList.contains("delete-comment")){
      await deleteRepComment(target.dataset.commentId);
      return;
    }
  
    if(target.dataset.action && target.dataset.commentId){
      await interactRepComment(target.dataset.commentId, target.dataset.action);
    }
  });
  
  el("rep-comment-input").addEventListener("click", ()=>{
    if(!isLoggedIn()) requireCommentLogin();
  });
  
  const THUMB_UP_SVG=`<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M1 21h4V9H1v12zm22-11c0-1.1-.9-2-2-2h-6.31l.95-4.57.03-.32c0-.41-.17-.79-.44-1.06L14.17 1 7.59 7.59C7.22 7.95 7 8.45 7 9v10c0 1.1.9 2 2 2h9c.83 0 1.54-.5 1.84-1.22l3.02-7.05c.09-.23.14-.47.14-.73v-2z"/></svg>`;
  const THUMB_DOWN_SVG=`<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M15 3H6c-.83 0-1.54.5-1.84 1.22l-3.02 7.05c-.09.23-.14.47-.14.73v2c0 1.1.9 2 2 2h6.31l-.95 4.57-.03.32c0 .41.17.79.44 1.06L9.83 23l6.59-6.59c.36-.36.58-.86.58-1.41V5c0-1.1-.9-2-2-2zm4 0v12h4V3h-4z"/></svg>`;
  const userVotesByBioguide=Object.create(null);

  function getVoteTotalsForBioguide(bioguideId){
    const totals=voteSummary[bioguideId]||{};
    return {
      likes:Number(totals.likes)||0,
      dislikes:Number(totals.dislikes)||0,
    };
  }

  function setVoteButtons(vote){
    const up=el("rep-vote-up");
    const down=el("rep-vote-down");
    if(!up || !down) return;
    up.classList.toggle("active", vote==="up");
    up.classList.toggle("up", vote==="up");
    down.classList.toggle("active", vote==="down");
    down.classList.toggle("down", vote==="down");
  }
  
  function setVoteCounts(likes, dislikes){
    const upCount=el("rep-vote-up-count");
    const downCount=el("rep-vote-down-count");
    if(upCount) upCount.textContent=String(likes ?? 0);
    if(downCount) downCount.textContent=String(dislikes ?? 0);
  }

  function syncRepTableVoteRow(bioguideId){
    if(!bioguideId || !isMembersSectionOpen()) return;
    const row=el("rep-table-body")?.querySelector(`tr[data-bioguide-id="${CSS.escape(bioguideId)}"]`);
    if(!row) return;
    const { likes, dislikes }=getVoteTotalsForBioguide(bioguideId);
    const userVote=userVotesByBioguide[bioguideId]||null;
    const upBtn=row.querySelector(".rep-table-vote-btn[data-vote=\"up\"]");
    const downBtn=row.querySelector(".rep-table-vote-btn[data-vote=\"down\"]");
    const upCount=row.querySelector(".rep-table-vote-count[data-vote=\"up\"]");
    const downCount=row.querySelector(".rep-table-vote-count[data-vote=\"down\"]");
    if(upCount) upCount.textContent=String(likes);
    if(downCount) downCount.textContent=String(dislikes);
    if(upBtn){
      upBtn.classList.toggle("active", userVote==="up");
      upBtn.classList.toggle("up", userVote==="up");
    }
    if(downBtn){
      downBtn.classList.toggle("active", userVote==="down");
      downBtn.classList.toggle("down", userVote==="down");
    }
  }

  function renderRepTableVoteControls(rep){
    const bid=String(rep?.bioguideId||"").trim();
    const { likes, dislikes }=getVoteTotalsForBioguide(bid);
    const userVote=userVotesByBioguide[bid]||null;
    return `
      <div class="rep-table-vote-actions" data-bioguide-id="${escapeHtml(bid)}">
        <div class="rep-table-vote-item">
          <button type="button" class="rep-table-vote-btn${userVote==="up" ? " active up" : ""}" data-vote="up" aria-label="Thumbs up ${escapeHtml(rep?.name||"")}">
            ${THUMB_UP_SVG}
          </button>
          <span class="rep-table-vote-count" data-vote="up">${likes}</span>
        </div>
        <div class="rep-table-vote-item">
          <button type="button" class="rep-table-vote-btn${userVote==="down" ? " active down" : ""}" data-vote="down" aria-label="Thumbs down ${escapeHtml(rep?.name||"")}">
            ${THUMB_DOWN_SVG}
          </button>
          <span class="rep-table-vote-count" data-vote="down">${dislikes}</span>
        </div>
      </div>`;
  }
  
  async function loadRepVote(bioguideId){
    setVoteButtons(null);
    setVoteCounts(0, 0);
    if(!bioguideId) return;
  
    const params=new URLSearchParams({ bioguideId });
    const uid=getUserUID();
    if(uid) params.set("uid", uid);
  
    try{
      const res=await fetch(`${REPS_API}/reps/vote?${params}`);
      if(!res.ok) return;
      const data=await res.json();
      const vote=data.vote || null;
      if(vote==="up" || vote==="down") userVotesByBioguide[bioguideId]=vote;
      else delete userVotesByBioguide[bioguideId];
      if(data.likes!=null || data.dislikes!=null){
        voteSummary[bioguideId]={
          ...(voteSummary[bioguideId]||{}),
          likes:data.likes ?? 0,
          dislikes:data.dislikes ?? 0,
        };
      }
      setVoteButtons(vote);
      setVoteCounts(data.likes ?? 0, data.dislikes ?? 0);
      syncRepTableVoteRow(bioguideId);
    }catch(e){}
  }
  
  function requestLogin(){
    options.onLoginRequest?.();
  }

  function resolveVoteRep(repContext){
    if(repContext?.bioguideId) return repContext;
    if(currentRep?.bioguideId){
      return {
        bioguideId:currentRep.bioguideId,
        name:currentRep.name||"",
        state:currentRep.state||"",
      };
    }
    return null;
  }
  
  function getKnownUserVote(bioguideId){
    if(!bioguideId) return null;
    const cached=userVotesByBioguide[bioguideId];
    if(cached==="up" || cached==="down") return cached;
    if(currentRep?.bioguideId===bioguideId){
      if(el("rep-vote-up")?.classList.contains("active")) return "up";
      if(el("rep-vote-down")?.classList.contains("active")) return "down";
    }
    const row=el("rep-table-body")?.querySelector(`tr[data-bioguide-id="${CSS.escape(bioguideId)}"]`);
    if(row?.querySelector('.rep-table-vote-btn[data-vote="up"].active')) return "up";
    if(row?.querySelector('.rep-table-vote-btn[data-vote="down"].active')) return "down";
    return null;
  }

  // Clicking the already-selected thumb clears it; otherwise set that vote.
  function nextVoteAfterClick(vote, bioguideId){
    if(vote!=="up" && vote!=="down") return null;
    return getKnownUserVote(bioguideId)===vote ? null : vote;
  }

  function applyVoteUi(bioguideId, nextVote, likes, dislikes){
    if(nextVote==="up" || nextVote==="down") userVotesByBioguide[bioguideId]=nextVote;
    else delete userVotesByBioguide[bioguideId];
    if(likes!=null || dislikes!=null){
      voteSummary[bioguideId]={
        ...(voteSummary[bioguideId]||{}),
        likes:likes ?? 0,
        dislikes:dislikes ?? 0,
      };
    }
    if(currentRep?.bioguideId===bioguideId){
      setVoteButtons(nextVote);
      if(likes!=null || dislikes!=null) setVoteCounts(likes ?? 0, dislikes ?? 0);
    }
    syncRepTableVoteRow(bioguideId);
  }
  
  async function performRepVote(vote, repContext=null){
    const uid=getUserUID();
    if(!uid){
      requestLogin();
      return;
    }
    const rep=resolveVoteRep(repContext);
    if(!rep?.bioguideId) return;

    const bid=rep.bioguideId;
    const cardActive=currentRep?.bioguideId===bid;
    const upBtn=el("rep-vote-up");
    const downBtn=el("rep-vote-down");
    const tableBtns=[...((el("rep-table-body")?.querySelectorAll(`tr[data-bioguide-id="${CSS.escape(bid)}"] .rep-table-vote-btn`))||[])];
    const prevVote=getKnownUserVote(bid);
    const prevTotals=getVoteTotalsForBioguide(bid);
    if(cardActive){
      if(upBtn) upBtn.disabled=true;
      if(downBtn) downBtn.disabled=true;
    }
    tableBtns.forEach((btn)=>{ btn.disabled=true; });

    // Optimistic UI so re-clicking an active thumb unselects immediately.
    const optimisticLikes=prevTotals.likes
      + (vote==="up" ? 1 : 0) - (prevVote==="up" ? 1 : 0);
    const optimisticDislikes=prevTotals.dislikes
      + (vote==="down" ? 1 : 0) - (prevVote==="down" ? 1 : 0);
    applyVoteUi(
      bid,
      vote,
      Math.max(0, optimisticLikes),
      Math.max(0, optimisticDislikes)
    );

    try{
      const res=await fetch(`${REPS_API}/reps/vote`,{
        method:"POST",
        headers:{"Content-Type":"application/json"},
        body:JSON.stringify({
          uid,
          bioguideId:bid,
          // "clear" is explicit so proxies/JSON never drop a null vote.
          vote: vote==null ? "clear" : vote,
          congress:parseInt(getCongress(),10),
          chamber:getChamber()
        })
      });
      if(!res.ok){
        const err=await res.json().catch(()=>({}));
        throw new Error(err.error || "Failed to save vote");
      }
      const data=await res.json();
      const nextVote=(data.vote==="up" || data.vote==="down") ? data.vote : null;
      applyVoteUi(bid, nextVote, data.likes ?? 0, data.dislikes ?? 0);
      voteSummary[bid]={
        ...(voteSummary[bid]||{}),
        likes:data.likes ?? 0,
        dislikes:data.dislikes ?? 0,
        name:voteSummary[bid]?.name || rep.name || "",
        state:voteSummary[bid]?.state || rep.state || "",
      };
      const likesHadCurrent=el("most-likes-select")?.value===bid;
      const dislikesHadCurrent=el("most-dislikes-select")?.value===bid;
      populateMostLikesSelect();
      populateMostDislikesSelect();
      const rankRep=currentRep?.bioguideId===bid ? currentRep : { ...rep, bioguideId:bid };
      if(likesHadCurrent) setActiveRankSelect("most-likes-select", rankRep);
      else if(dislikesHadCurrent) setActiveRankSelect("most-dislikes-select", rankRep);
    }catch(e){
      // Roll back optimistic UI on failure.
      applyVoteUi(bid, prevVote, prevTotals.likes, prevTotals.dislikes);
      alert(e.message);
    }finally{
      if(upBtn) upBtn.disabled=false;
      if(downBtn) downBtn.disabled=false;
      tableBtns.forEach((btn)=>{ btn.disabled=false; });
    }
  }
  
  async function submitRepVote(vote, repContext=null){
    const target=resolveVoteRep(repContext);
    const nextVote=nextVoteAfterClick(vote, target?.bioguideId);
    if(!getUserUID()){
      const performed = await options.onVoteRequest?.(vote);
      if(performed) await performRepVote(nextVote, target);
      return;
    }
    await performRepVote(nextVote, target);
  }
  
  el("rep-vote-up").addEventListener("click",()=>submitRepVote("up"));
  el("rep-vote-down").addEventListener("click",()=>submitRepVote("down"));
  
  function formatRepDate(d){
    if(!d) return "";
    if(/^\d{4}-\d{2}-\d{2}$/.test(d)){
      const [y,m,dy]=d.split("-");
      return `${m}-${dy}-${y}`;
    }
    if(/^\d{4}-\d{2}$/.test(d)){
      const [y,m]=d.split("-");
      return `${m}-${y}`;
    }
    return d;
  }
  
  function parseRepDateParts(d){
    if(!d) return null;
    if(/^\d{4}-\d{2}-\d{2}$/.test(d)){
      const [y,m,day]=d.split("-").map(Number);
      return {y,m,day};
    }
    if(/^\d{4}-\d{2}$/.test(d)){
      const [y,m]=d.split("-").map(Number);
      return {y,m,day:1};
    }
    if(/^\d{4}$/.test(d)){
      return {y:Number(d),m:1,day:1};
    }
    return null;
  }
  
  function todayRepDateParts(){
    const now=new Date();
    return {y:now.getFullYear(),m:now.getMonth()+1,day:now.getDate()};
  }
  
  function calcRepAgeYears(birth, asOfDate){
    const b=parseRepDateParts(birth);
    const e=parseRepDateParts(asOfDate)||todayRepDateParts();
    if(!b) return null;
    let age=e.y-b.y;
    if(e.m<b.m || (e.m===b.m && e.day<b.day)) age--;
    return age>=0?age:null;
  }
  
  function formatRepAge(birth, asOfDate){
    const age=calcRepAgeYears(birth, asOfDate);
    if(age===null) return "";
    return ` (${age} ${age===1?"year":"years"})`;
  }
  
  function renderRepDetails(rep){
    const allTerms=rep.allTerms||[];
    const rows=[];
    const selectedCongress=parseInt(getCongress(),10);
    const selectedChamber=getChamber(); // "house" | "senate"

    const houseTerms=allTerms.filter(t=>(t.chamber||"").toLowerCase().includes("house")||t.chamber==="Representative"||t.type==="rep");
    const senateTerms=allTerms.filter(t=>(t.chamber||"").toLowerCase().includes("senate")||t.chamber==="Senator"||t.type==="sen");

    function termMatchesSelection(t){
      const congress=parseInt(t.congress,10);
      if(!Number.isFinite(selectedCongress)||congress!==selectedCongress) return false;
      const ch=String(t.chamber||"").toLowerCase();
      const type=String(t.type||"").toLowerCase();
      if(selectedChamber==="senate"){
        return ch.includes("senate")||type==="sen"||ch.includes("senator");
      }
      return ch.includes("house")||type==="rep"||ch.includes("representative");
    }

    const activeTerm=
      allTerms.find(termMatchesSelection) ||
      (Number.isFinite(selectedCongress) && Number(rep.congress)===selectedCongress ? {
        congress:rep.congress,
        party:rep.party,
        state:rep.state,
        district:rep.district,
        chamber:selectedChamber==="senate"?"Senate":"House",
      } : null);

    const activePartyRaw=primaryParty(activeTerm?.party||rep.party);
    const activeAccent=activePartyRaw ? partyColor(activePartyRaw) : "";

    function accentSpan(text, enabled=true){
      const safe=escapeHtml(text);
      if(!enabled || !activeAccent) return safe;
      return `<span class="rep-detail-accent" style="color:${escapeHtml(activeAccent)}">${safe}</span>`;
    }

    function termSpan(text, highlight=false){
      return `<span class="rep-detail-term">${accentSpan(text, highlight)}</span>`;
    }

    function statesFromTerms(terms){
      const seen=new Set();
      const states=[];
      const ordered=[...terms].sort((a,b)=>Number(a.congress||0)-Number(b.congress||0));
      for(const t of ordered){
        const abbr=String(t?.state||"").trim().toUpperCase();
        if(!abbr || seen.has(abbr)) continue;
        seen.add(abbr);
        states.push(abbr);
      }
      return states;
    }

    function formatStateLabel(abbr){
      const name=ABBR_TO_NAME[abbr];
      return name ? `${name} (${abbr})` : abbr;
    }

    let electedStates=statesFromTerms(allTerms);
    if(!electedStates.length && rep.state){
      electedStates=String(rep.state)
        .split(/,\s*/)
        .map((s)=>s.trim().toUpperCase())
        .filter((s)=>s && !s.includes(" "));
      electedStates=[...new Set(electedStates)];
    }
    if(electedStates.length){
      const activeState=String(activeTerm?.state||rep.state||"").trim().toUpperCase();
      const value=electedStates.map((abbr)=>{
        const highlight=!!activeState && activeState===abbr;
        return accentSpan(formatStateLabel(abbr), highlight);
      }).join(", ");
      rows.push([electedStates.length>1?"States":"State", value]);
    }

    function formatHouseDistrictSuffix(term){
      const state=String(term?.state||"").trim().toUpperCase();
      if(!state) return "";
      const raw=term?.district;
      // Non-breaking space keeps "119th (NY-14)" on one line.
      if(raw===undefined||raw===null||raw==="") return `\u00A0(${state})`;
      return `\u00A0(${state}-${raw})`;
    }

    function buildChamberValueHtml(terms, isHouse){
      if(!terms.length) return null;
      const seen=new Set();
      const entries=[];
      for(const term of terms){
        const congress=parseInt(term.congress,10);
        if(!Number.isFinite(congress)||congress<=0) continue;
        const label=isHouse
          ? `${ordinal(congress)}${formatHouseDistrictSuffix(term)}`
          : ordinal(congress);
        if(seen.has(label)) continue;
        seen.add(label);
        entries.push({congress, label});
      }
      if(!entries.length) return null;
      entries.sort((a,b)=>a.congress-b.congress||a.label.localeCompare(b.label));
      const highlightChamber=
        (isHouse && selectedChamber==="house") ||
        (!isHouse && selectedChamber==="senate");
      return entries.map(({congress, label})=>{
        const highlight=highlightChamber && congress===selectedCongress;
        return termSpan(label, highlight);
      }).join(", ");
    }

    function normalizePartyKey(party){
      return String(party||"")
        .trim()
        .toLowerCase()
        .replace(/[–—]/g,"-")
        .replace(/\s+/g," ");
    }

    function partyPartsFromTerm(term){
      return partyList(term?.party);
    }

    function partiesFromTerms(terms){
      const seen=new Set();
      const parties=[];
      const ordered=[...terms].sort((a,b)=>Number(a.congress||0)-Number(b.congress||0));
      for(const t of ordered){
        for(const part of partyPartsFromTerm(t)){
          const key=normalizePartyKey(part);
          if(!key || seen.has(key)) continue;
          seen.add(key);
          parties.push(part);
        }
      }
      return parties;
    }

    const senateValue=buildChamberValueHtml(senateTerms, false);
    const houseValue=buildChamberValueHtml(houseTerms, true);
    if(senateValue) rows.push(["Senate", senateValue]);
    if(houseValue) rows.push(["House", houseValue]);

    if(rows.length===0){
      if(Number.isFinite(selectedCongress)&&selectedCongress>0){
        const chamberLabel=selectedChamber==="senate"?"Senate":"House";
        const label=chamberLabel==="House"
          ? `${ordinal(selectedCongress)}${formatHouseDistrictSuffix(rep)}`
          : ordinal(selectedCongress);
        rows.push([chamberLabel, termSpan(label, true)]);
      }
    }

    const parties=partiesFromTerms(allTerms);
    // Mid-term switchers store an ordered party array on the selected RepsTerm —
    // color every party in that array with its own partyColor (same as map/tally).
    const activePartyParts=partyPartsFromTerm(activeTerm);
    const activePartyKeys=new Set(
      activePartyParts.map(normalizePartyKey).filter(Boolean)
    );
    function partyAccentSpan(part){
      const color=partyColor(part);
      if(!color) return escapeHtml(part);
      return `<span class="rep-detail-accent" style="color:${escapeHtml(color)}">${escapeHtml(part)}</span>`;
    }
    if(parties.length){
      const value=parties.map((part)=>{
        const highlight=activePartyKeys.has(normalizePartyKey(part));
        return highlight ? partyAccentSpan(part) : escapeHtml(part);
      }).join(", ");
      rows.push([parties.length>1?"Parties":"Party", value]);
    }else if(activePartyParts.length){
      const value=activePartyParts.map((part)=>partyAccentSpan(part)).join(
        activePartyParts.length>1 ? " → " : ""
      );
      rows.push([activePartyParts.length>1?"Parties":"Party", value]);
    }else if(activePartyRaw){
      const label=activePartyRaw.startsWith("D")?"Democrat":activePartyRaw.startsWith("R")?"Republican":activePartyRaw;
      rows.push(["Party", partyAccentSpan(label)]);
    }
    if(rep.birth) rows.push(["Born", escapeHtml(formatRepDate(rep.birth)+(rep.death?"":formatRepAge(rep.birth)))]);
    if(rep.death) rows.push(["Died", escapeHtml(formatRepDate(rep.death)+formatRepAge(rep.birth, rep.death))]);

    el("rc-details").innerHTML=rows.map(([l,v])=>
      `<span class="rep-detail-label">${escapeHtml(l)}</span><span class="rep-detail-value">${v}</span>`
    ).join("");
  }
  
  function updateRepBioguideLink(bioguideId){
    const link=el("rc-bioguide");
    if(!link) return;
    if(bioguideId){
      link.href=`https://bioguide.congress.gov/search/bio/${encodeURIComponent(bioguideId)}`;
      link.textContent=bioguideId;
      link.hidden=false;
    }else{
      link.removeAttribute("href");
      link.textContent="";
      link.hidden=true;
    }
  }

  function getRepBiography(rep){
    const bio=(rep?.biography || rep?.Bio || rep?.bio || "").trim();
    return bio;
  }

  function hasRepNetWorth(rep){
    const n=Number(rep?.networth);
    return Number.isFinite(n) && n>0;
  }

  function getRepNetWorth(rep){
    const n=Number(rep?.networth);
    return Number.isFinite(n) && n>0 ? n : null;
  }

  function renderAiChips(rep=currentRep){
    const chipQuestions=["biography"];
    if(hasRepNetWorth(rep)) chipQuestions.push("net worth");
    chipQuestions.push("legislation", "committees", "fun fact");
    const chipsContainer=el("ai-chips");
    if(!chipsContainer) return;
    chipsContainer.innerHTML=chipQuestions.map((q,i)=>`<button class="ai-chip" data-idx="${i}">${q}</button>`).join("");
    chipsContainer.querySelectorAll(".ai-chip").forEach((btn,i)=>{
      btn.addEventListener("click", function(e){
        e.preventDefault();
        e.stopPropagation();
        const label=chipQuestions[i];
        if(label==="committees"){
          askAI(
            "committees",
            "list all committees this politician has ever served on"
          );
        }else{
          askAI(label);
        }
      });
    });
  }

  async function loadRepProfile(bioguideId){
    if(!bioguideId) return;
    try{
      const res=await fetch(`${REPS_API}/reps/${encodeURIComponent(bioguideId)}`);
      if(!res.ok) return;
      const full=await res.json();
      if(currentRep?.bioguideId!==bioguideId) return;
      const hadNetWorth=hasRepNetWorth(currentRep);
      currentRep={
        ...currentRep,
        birth:full.birth||currentRep.birth,
        death:full.death||currentRep.death,
        image:full.image||currentRep.image,
        url:full.url||currentRep.url,
        biography:full.biography||full.Bio||full.bio||currentRep.biography||"",
        networth:full.networth ?? currentRep.networth,
        allTerms:Array.isArray(full.terms)&&full.terms.length?full.terms:(currentRep.allTerms||[]),
      };
      el("rc-photo").src=currentRep.image||"https://via.placeholder.com/100?text=?";
      renderRepDetails(currentRep);
      if(hadNetWorth!==hasRepNetWorth(currentRep)) renderAiChips(currentRep);
      scheduleNotifyParentHeight();
    }catch(e){}
  }

  async function showStoredBiography(){
    if(!currentRep?.bioguideId) return;
    const bioguideId=currentRep.bioguideId;
    const msgs=el("ai-msgs");
    msgs.innerHTML+=`<div class="ai-msg user">biography</div><div class="ai-msg bot loading" id="ai-loading">Loading...</div>`;
    msgs.scrollTop=msgs.scrollHeight;

    let bio=getRepBiography(currentRep);
    if(!bio){
      try{
        const res=await fetch(`${REPS_API}/reps/${encodeURIComponent(bioguideId)}`);
        if(res.ok){
          const full=await res.json();
          if(currentRep?.bioguideId===bioguideId){
            currentRep={
              ...currentRep,
              biography:full.biography||full.Bio||full.bio||"",
            };
            bio=getRepBiography(currentRep);
          }
        }
      }catch(e){}
    }

    if(currentRep?.bioguideId!==bioguideId) return;
    const loading=el("ai-loading");
    if(loading) loading.remove();
    const text=bio || "No biography available.";
    msgs.innerHTML+=`<div class="ai-msg bot">${escapeHtml(text).replace(/\n/g,"<br>")}</div>`;
    msgs.scrollTop=msgs.scrollHeight;
    scheduleNotifyParentHeight();
  }

  async function showStoredNetWorth(){
    if(!currentRep?.bioguideId) return;
    const bioguideId=currentRep.bioguideId;
    const msgs=el("ai-msgs");
    msgs.innerHTML+=`<div class="ai-msg user">net worth</div><div class="ai-msg bot loading" id="ai-loading">Loading...</div>`;
    msgs.scrollTop=msgs.scrollHeight;

    let value=getRepNetWorth(currentRep);
    if(value==null){
      try{
        const res=await fetch(`${REPS_API}/reps/${encodeURIComponent(bioguideId)}`);
        if(res.ok){
          const full=await res.json();
          if(currentRep?.bioguideId===bioguideId){
            currentRep={
              ...currentRep,
              networth:full.networth ?? currentRep.networth,
            };
            value=getRepNetWorth(currentRep);
          }
        }
      }catch(e){}
    }

    if(currentRep?.bioguideId!==bioguideId) return;
    const loading=el("ai-loading");
    if(loading) loading.remove();
    const text=value!=null ? formatRepTableNetWorth(value) : "No net worth available.";
    msgs.innerHTML+=`<div class="ai-msg bot">${escapeHtml(text)}</div>`;
    msgs.scrollTop=msgs.scrollHeight;
    scheduleNotifyParentHeight();
  }
  
  function isRepCardPopupOpen(){
    const sec=el("rep-section");
    return !!sec?.classList.contains("visible") && sec.classList.contains("is-popup");
  }

  function closeRepCard(){
    const sec=el("rep-section");
    if(!sec) return;
    sec.classList.remove("visible","is-popup");
    sec.setAttribute("aria-modal","false");
    const closeBtn=el("rep-card-close");
    if(closeBtn) closeBtn.hidden=true;
    currentRep=null;
    scheduleNotifyParentHeight();
  }

  function ensureRepCardPopupHandlers(){
    const sec=el("rep-section");
    if(!sec || sec.dataset.popupBound==="1") return;
    sec.dataset.popupBound="1";
    el("rep-card-close")?.addEventListener("click",(event)=>{
      event.preventDefault();
      closeRepCard();
    });
    sec.addEventListener("click",(event)=>{
      if(!sec.classList.contains("is-popup")) return;
      if(event.target===sec) closeRepCard();
    });
    function onRepCardKeydown(event){
      if(event.key!=="Escape") return;
      if(!isRepCardPopupOpen()) return;
      event.preventDefault();
      event.stopPropagation();
      closeRepCard();
    }
    document.addEventListener("keydown", onRepCardKeydown, true);
    addCleanup(()=>document.removeEventListener("keydown", onRepCardKeydown, true));
  }

  function openRepCard(rep, options={}){
    const asPopup=!!options.popup;
    const shouldScroll=!asPopup && options.scroll!==false;
    currentRep=rep; aiHistory=[];
    closeSharedBillsCard();
    ensureRepCardPopupHandlers();
  
    el("rc-photo").src=rep.image||"https://via.placeholder.com/100?text=?";
    el("rc-name").textContent=rep.name||"Unknown";
    updateRepBioguideLink(rep.bioguideId);
    renderRepDetails(rep);
    loadRepProfile(rep.bioguideId);
    renderAiChips(rep);
  
    // Show login notice if not logged in
  
    el("ai-msgs").innerHTML="";
  
    loadRepVote(rep.bioguideId);
    loadRepComments(rep.bioguideId).finally(()=>{
      scheduleNotifyParentHeight();
      if(shouldScroll) notifyRepCardOpened();
    });
  
    if(options.rankSelectId){
      setActiveRankSelect(options.rankSelectId, rep);
    } else if(!asPopup){
      clearRankSelects();
    }
  
    if(!asPopup) closeRepTable();
    const sec=el("rep-section");
    const closeBtn=el("rep-card-close");
    sec.classList.toggle("is-popup", asPopup);
    sec.setAttribute("aria-modal", asPopup ? "true" : "false");
    if(closeBtn) closeBtn.hidden=!asPopup;
    sec.classList.add("visible");
    scheduleNotifyParentHeight();
    if(shouldScroll){
      setTimeout(()=>{ notifyRepCardOpened(); },120);
      setTimeout(()=>{ notifyRepCardOpened(); },450);
    }
  }

  function repFromMembersTableRow(bioguideId){
    const bid=String(bioguideId||"").trim();
    if(!bid) return null;
    const fromAll=allReps.find((r)=>r.bioguideId===bid);
    if(fromAll) return fromAll;
    const row=repTableRows.find((r)=>r.bioguideId===bid);
    if(!row) return null;
    return {
      bioguideId:bid,
      name:row.name||"Unknown",
      party:row.party||"?",
      parties:partyList(row.party),
      state:row.state||"",
      gender:row.gender||"",
      district:row.district,
      age:row.age,
      networth:row.networth,
      billsSponsored:row.billsSponsored,
      billsCosponsored:row.billsCosponsored,
      image:"",
      url:"",
      allTerms:[],
    };
  }
  
  async function askAI(q, instruction=null){
    if(!q) q=el("ai-input").value.trim();
    if(!q) return;
    if(!currentRep?.bioguideId) return;

    const displayQuestion=String(q).trim();
    const questionForModel=String(instruction||q).trim();
    const normalized=displayQuestion.toLowerCase();
    if(normalized==="biography" || normalized==="bio"){
      el("ai-input").value="";
      await showStoredBiography();
      return;
    }
    if(normalized==="net worth" || normalized==="networth"){
      el("ai-input").value="";
      await showStoredNetWorth();
      return;
    }
  
    const uid=getUserUID();
    if(!uid){
      requestLogin();
      return;
    }
  
    el("ai-input").value="";
    const msgs=el("ai-msgs");
    msgs.innerHTML+=`<div class="ai-msg user">${escapeHtml(displayQuestion)}</div><div class="ai-msg bot loading" id="ai-loading">Thinking...</div>`;
    msgs.scrollTop=msgs.scrollHeight;
  
    const history=aiHistory.map(item=>({
      role:item.role,
      text:item.parts?.[0]?.text||""
    }));
  
    try{
      const res=await fetch(`${REPS_API}/reps/ai/chat`,{
        method:"POST",
        headers:{"Content-Type":"application/json"},
        body:JSON.stringify({
          uid,
          bioguideId:currentRep.bioguideId,
          question:questionForModel,
          history
        })
      });
      const data=await res.json().catch(()=>({}));
      if(!res.ok) throw new Error(data.error || "Failed to get AI response");
  
      const answer=data.answer||"Sorry, no response.";
      aiHistory.push({role:"user",parts:[{text:questionForModel}]});
      aiHistory.push({role:"model",parts:[{text:answer}]});
      el("ai-loading").remove();
      const formatted = answer.replace(/\*\*(.*?)\*\*/g,'<strong>$1</strong>').replace(/\n/g,'<br>');
      msgs.innerHTML+=`<div class="ai-msg bot">${formatted}</div>`;
      msgs.scrollTop=msgs.scrollHeight;
    }catch(e){
      el("ai-loading").remove();
      msgs.innerHTML+=`<div class="ai-msg bot">Error: ${escapeHtml(e.message)}</div>`;
      msgs.scrollTop=msgs.scrollHeight;
    }
  }
  
  el("ai-btn").addEventListener("click",()=>askAI(null));
  el("ai-input").addEventListener("keydown",e=>{if(e.key==="Enter")askAI(null);});
  
  el("chamber-select").addEventListener("change", async ()=>{
    await loadData();
    if(isZoomed && zoomedStateAbbr){
      refreshZoomedState(zoomedStateAbbr);
    }
    const ageChamber=el("age-chart-chamber");
    const genderChamber=el("gender-chart-chamber");
    const partyChamber=el("party-chart-chamber");
    if(ageChamber) ageChamber.value=getChamber();
    if(genderChamber) genderChamber.value=getChamber();
    if(partyChamber) partyChamber.value=getChamber();
    if(el("age-chart-overlay") && !el("age-chart-overlay").classList.contains("hidden")){
      loadAgeChart();
    }
    if(el("gender-chart-overlay") && !el("gender-chart-overlay").classList.contains("hidden")){
      loadGenderChart();
    }
    if(el("party-chart-overlay") && !el("party-chart-overlay").classList.contains("hidden")){
      loadPartyChart();
    }
    if(isMembersSectionOpen()) await loadRepTableForCongress(getCongress());
  });
  el("congress-select").addEventListener("change", async ()=>{
    if(isZoomed) zoomOut();
    await loadData();
    if(isMembersSectionOpen()) await loadRepTableForCongress(getCongress());
  });

  attachRankSelectHandler("most-likes-select");
  attachRankSelectHandler("most-dislikes-select");
  
  function getChamber(){ return el("chamber-select").value; }
  function getCongress(){ return el("congress-select").value; }
  function showSpinner(on){ el("spinner").classList.toggle("active",on); }

  const BIOGUIDE_URL_PREFIX = "https://bioguide.congress.gov/search/bio/";
  let repTableCongress = null;
  let repTableRows = [];
  let repTableSort = { key: "geo", dir: "asc" };

  function resetRepTableLayout(){
    const modal=el("rep-table-modal");
    if(!modal) return;
    modal.style.width="";
    modal.style.height="";
    const wrap=modal.querySelector(".rep-table-wrap");
    if(wrap) wrap.style.width="";
    const table=modal.querySelector(".rep-table");
    if(table){
      table.classList.remove("rep-table-stretched");
      table.querySelectorAll("thead th").forEach((th)=>{ th.style.width=""; });
    }
  }

  function isMembersSectionOpen(){
    return !!el("members-section")?.classList.contains("visible");
  }

  function setMembersButtonActive(active){
    // Members/Bills moved to the View dropdown; keep this for call-site compatibility.
    void active;
  }

  function scrollMembersSectionIntoView(){
    const sec=el("members-section");
    if(!sec) return;
    scheduleNotifyParentHeight();
    setTimeout(()=>{
      sec.scrollIntoView({ behavior:"smooth", block:"start" });
      scheduleNotifyParentHeight();
    },120);
  }

  function getMapFilterLabels(){
    const congressSel=el("congress-select");
    const chamberSel=el("chamber-select");
    const congressLabel=congressSel?.selectedOptions?.[0]?.textContent?.trim() || getCongress();
    const chamberValue=getChamber();
    const chamberLabel=chamberSel?.selectedOptions?.[0]?.textContent?.trim() ||
      (chamberValue==="senate" ? "Senate" : "House");
    return { congressLabel, chamberLabel };
  }

  function formatRepTableState(state){
    const abbr=String(state||"").trim().toUpperCase();
    return abbr || "—";
  }

  function formatRepTableDistrict(state, district){
    const abbr=String(state||"").trim().toUpperCase();
    if(!abbr) return "—";
    if(district===undefined||district===null||district==="") return abbr;
    return `${abbr}-${district}`;
  }

  function formatRepTableNetWorth(value){
    const n=Number(value);
    if(!Number.isFinite(n) || n<=0) return "—";
    if(n>=1e9){
      const scaled=n/1e9;
      const text=scaled>=10 ? scaled.toFixed(0) : String(Math.round(scaled*10)/10);
      return `$${text}B`;
    }
    if(n>=1e6){
      const scaled=n/1e6;
      const text=scaled>=10 ? scaled.toFixed(0) : String(Math.round(scaled*10)/10);
      return `$${text}M`;
    }
    return `$${Math.round(n).toLocaleString("en-US")}`;
  }

  function getMostRecentCongress(){
    const sel=el("congress-select");
    if(!sel) return null;
    const values=[...sel.options]
      .map((opt)=>parseInt(opt.value, 10))
      .filter((n)=>Number.isFinite(n) && n>0);
    if(!values.length) return null;
    return Math.max(...values);
  }

  function hasRepTableNetWorth(rows){
    return (rows||[]).some((rep)=>{
      const n=Number(rep?.networth);
      return Number.isFinite(n) && n>0;
    });
  }

  function updateRepTableNetWorthColumn(rows){
    const table=el("rep-table-modal")?.querySelector(".rep-table");
    if(!table) return false;
    const selected=parseInt(repTableCongress ?? getCongress(), 10);
    const mostRecent=getMostRecentCongress();
    const show=Number.isFinite(selected)
      && mostRecent!=null
      && selected===mostRecent
      && hasRepTableNetWorth(rows);
    const wasShowing=table.classList.contains("rep-table-has-networth");
    table.classList.toggle("rep-table-has-networth", show);
    if(show!==wasShowing){
      table.classList.remove("rep-table-stretched");
      table.querySelectorAll("thead th").forEach((th)=>{ th.style.width=""; });
      if(show && !wasShowing) resetRepTableLayout();
    }
    return show;
  }

  function hasRepTableBillCounts(rows){
    return (rows||[]).some((rep)=>{
      const s=Number(rep?.billsSponsored);
      const c=Number(rep?.billsCosponsored);
      return Number.isFinite(s) || Number.isFinite(c);
    });
  }

  function updateRepTableBillsColumns(rows){
    const table=el("rep-table-modal")?.querySelector(".rep-table");
    if(!table) return false;
    const show=hasRepTableBillCounts(rows);
    const wasShowing=table.classList.contains("rep-table-has-bills");
    table.classList.toggle("rep-table-has-bills", show);
    if(show!==wasShowing){
      table.classList.remove("rep-table-stretched");
      table.querySelectorAll("thead th").forEach((th)=>{ th.style.width=""; });
      if(show && !wasShowing) resetRepTableLayout();
    }
    return show;
  }

  function formatRepTableBillCount(value){
    const n=Number(value);
    if(!Number.isFinite(n)) return "—";
    return String(Math.round(n));
  }

  function compareRepTableRowsByKey(a, b, key){
    const emptyLast=(val)=>{
      if(val===undefined||val===null) return true;
      if(typeof val==="string" && !val.trim()) return true;
      return false;
    };

    if(key==="geo"){
      const stateCmp=String(a.state||"").localeCompare(String(b.state||""));
      if(stateCmp!==0) return stateCmp;
      const aEmpty=emptyLast(a.district);
      const bEmpty=emptyLast(b.district);
      if(aEmpty!==bEmpty) return aEmpty ? 1 : -1;
      const aNum=Number(a.district);
      const bNum=Number(b.district);
      if(Number.isFinite(aNum) && Number.isFinite(bNum) && aNum!==bNum) return aNum-bNum;
      return (a.name||"").localeCompare(b.name||"");
    }

    if(key==="age" || key==="networth" || key==="billsSponsored" || key==="billsCosponsored"){
      const aEmpty=emptyLast(a[key]);
      const bEmpty=emptyLast(b[key]);
      if(aEmpty!==bEmpty) return aEmpty ? 1 : -1;
      const aNum=Number(a[key]);
      const bNum=Number(b[key]);
      if(Number.isFinite(aNum) && Number.isFinite(bNum) && aNum!==bNum) return aNum-bNum;
      return (a.name||"").localeCompare(b.name||"");
    }

    const aVal=a[key];
    const bVal=b[key];
    const aEmpty=emptyLast(aVal);
    const bEmpty=emptyLast(bVal);
    if(aEmpty!==bEmpty) return aEmpty ? 1 : -1;
    const cmp=String(aVal||"").localeCompare(String(bVal||""), undefined, { sensitivity: "base", numeric: true });
    if(cmp!==0) return cmp;
    return (a.name||"").localeCompare(b.name||"");
  }

  function sortRepTableRows(rows, sort=repTableSort){
    const dir=sort.dir==="desc" ? -1 : 1;
    return [...rows].sort((a, b)=>dir * compareRepTableRowsByKey(a, b, sort.key));
  }

  function termMatchesPartyFilter(termParty, partyKey){
    if(!partyKey) return true;
    return partyList(termParty).some((p)=>normalizePartyName(p)===partyKey);
  }

  function buildRepTableRows(raw){
    const rows=[];
    (raw||[]).forEach((rep)=>{
      (rep.terms||[]).forEach((term)=>{
        if(!termMatchesPartyFilter(term.party, selectedMapPartyKey)) return;
        rows.push({
          bioguideId:rep.bioguideId||"",
          name:rep.name||"Unknown",
          state:term.state||"",
          district:term.district,
          party:formatPartyLabel(term.party)||primaryParty(term.party),
          gender:rep.gender||"",
          age:term.age,
          networth:rep.networth,
          billsSponsored:term.billsSponsored,
          billsCosponsored:term.billsCosponsored,
        });
      });
      if(!(rep.terms||[]).length && rep.bioguideId){
        if(!termMatchesPartyFilter(rep.party, selectedMapPartyKey)) return;
        rows.push({
          bioguideId:rep.bioguideId,
          name:rep.name||"Unknown",
          state:rep.state||"",
          district:rep.district,
          party:formatPartyLabel(rep.party)||primaryParty(rep.party),
          gender:rep.gender||"",
          age:rep.age,
          networth:rep.networth,
          billsSponsored:rep.billsSponsored,
          billsCosponsored:rep.billsCosponsored,
        });
      }
    });
    return rows;
  }

  function buildRepTableRowsFromLoadedReps(){
    return allReps
      .filter((rep)=>repMatchesPartyFilter(rep, selectedMapPartyKey))
      .map((rep)=>({
        bioguideId:rep.bioguideId||"",
        name:rep.name||"Unknown",
        state:rep.state||"",
        district:rep.district,
        party:(Array.isArray(rep.parties) && rep.parties.length
          ? rep.parties.join(" → ")
          : (rep.party||"")),
        gender:rep.gender||"",
        age:rep.age,
        networth:rep.networth,
        billsSponsored:rep.billsSponsored,
        billsCosponsored:rep.billsCosponsored,
      }));
  }

  function updateRepTableGeoHeader(chamber){
    const th=el("rep-table-col-geo");
    if(!th) return;
    th.textContent=chamber==="senate" ? "State" : "District";
  }

  function updateRepTableSortHeaders(){
    root.querySelectorAll(".rep-table th.rep-table-sortable").forEach((th)=>{
      const key=th.getAttribute("data-sort");
      if(key===repTableSort.key){
        th.setAttribute("aria-sort", repTableSort.dir==="desc" ? "descending" : "ascending");
      }else{
        th.setAttribute("aria-sort", "none");
      }
    });
  }

  function formatRepTableCountList(entries, labelFn){
    if(!entries.length) return "—";
    return entries.map((entry)=>{
      const label=typeof labelFn==="function" ? labelFn(entry) : entry.name;
      return `${entry.count} ${label}`;
    }).join("\n");
  }

  function usesRepTablePartyAbbreviations(congress){
    const n=parseInt(congress, 10);
    return Number.isFinite(n) && n>=87;
  }

  function formatRepTablePartyTotalLabel(entry, congress){
    if(!usesRepTablePartyAbbreviations(congress)) return entry.name;
    if(entry.key==="republican") return "(R)";
    if(entry.key==="democrat") return "(D)";
    if(entry.key==="independent") return "(I)";
    return entry.name;
  }

  function formatRepTableGenderTotalLabel(entry){
    if(entry.name==="Male") return "(M)";
    if(entry.name==="Female") return "(F)";
    return entry.name;
  }

  function summarizeRepTableRows(rows, congress){
    const parties={};
    const genders={};
    let ageSum=0;
    let ageCount=0;
    const netWorthValues=[];

    (rows||[]).forEach((rep)=>{
      const party=String(rep.party||"").trim().replace(/\s+/g," ");
      if(party && party!=="?"){
        const key=normalizePartyName(party);
        if(!parties[key]) parties[key]={ key, name:party, count:0 };
        parties[key].count+=1;
      }

      const genderLabel=normalizeGenderLabel(rep.gender) || String(rep.gender||"").trim();
      if(genderLabel){
        if(!genders[genderLabel]) genders[genderLabel]={ name:genderLabel, count:0 };
        genders[genderLabel].count+=1;
      }

      const age=Number(rep.age);
      if(Number.isFinite(age)){
        ageSum+=age;
        ageCount+=1;
      }

      const networth=Number(rep.networth);
      if(Number.isFinite(networth) && networth>0){
        netWorthValues.push(networth);
      }
    });

    const partyEntries=Object.values(parties).sort((a, b)=>{
      if(b.count!==a.count) return b.count-a.count;
      return a.name.localeCompare(b.name);
    });
    const genderEntries=Object.values(genders).sort((a, b)=>{
      if(b.count!==a.count) return b.count-a.count;
      return a.name.localeCompare(b.name);
    });
    const avgAge=ageCount
      ? Math.round((ageSum/ageCount)*10)/10
      : null;
    const avgNetWorth=netWorthValues.length
      ? Math.round(netWorthValues.reduce((sum, n)=>sum+n, 0)/netWorthValues.length)
      : null;
    const medianNetWorth=(()=>{
      const n=netWorthValues.length;
      if(!n) return null;
      const sorted=netWorthValues.slice().sort((a, b)=>a-b);
      const mid=Math.floor(n/2);
      return n%2===0
        ? Math.round((sorted[mid-1]+sorted[mid])/2)
        : Math.round(sorted[mid]);
    })();

    const networthLines=[];
    if(avgNetWorth!==null){
      networthLines.push(`${formatRepTableNetWorth(avgNetWorth)}\u00a0Ave`);
    }
    if(medianNetWorth!==null){
      networthLines.push(`${formatRepTableNetWorth(medianNetWorth)}\u00a0Med`);
    }

    let sponsoredSum=0, sponsoredCount=0, cosponsoredSum=0, cosponsoredCount=0;
    (rows||[]).forEach((rep)=>{
      const s=Number(rep.billsSponsored);
      if(Number.isFinite(s)){ sponsoredSum+=s; sponsoredCount+=1; }
      const c=Number(rep.billsCosponsored);
      if(Number.isFinite(c)){ cosponsoredSum+=c; cosponsoredCount+=1; }
    });

    return {
      party:formatRepTableCountList(
        partyEntries,
        (entry)=>formatRepTablePartyTotalLabel(entry, congress)
      ),
      gender:formatRepTableCountList(genderEntries, formatRepTableGenderTotalLabel)
        .replace(/ /g, "\u00a0"),
      age:avgAge===null ? "—" : `Average\n${avgAge} yrs`,
      networth:networthLines.join("\n"),
      billsSponsored:sponsoredCount ? `Total\n${sponsoredSum}` : "",
      billsCosponsored:cosponsoredCount ? `Total\n${cosponsoredSum}` : "",
    };
  }

  /** Give every visible column its content width plus an equal share of leftover space. */
  function syncRepTableColumnWidths(){
    const modal=el("rep-table-modal");
    const wrap=modal?.querySelector(".rep-table-wrap");
    const table=modal?.querySelector(".rep-table");
    if(!modal||!wrap||!table) return;
    const headers=[...table.querySelectorAll("thead tr:first-child th")];
    if(!headers.length) return;

    const visibleHeaders=headers.filter((th)=>getComputedStyle(th).display!=="none");
    table.classList.remove("rep-table-stretched");
    headers.forEach((th)=>{ th.style.width=""; });

    const headRow=table.querySelector("thead tr:first-child");
    if(headRow){
      table.style.setProperty("--rep-table-head-height", `${Math.ceil(headRow.getBoundingClientRect().height)}px`);
    }

    if(!visibleHeaders.length) return;

    const natural=visibleHeaders.map((th)=>th.getBoundingClientRect().width);
    const totalNatural=natural.reduce((sum, w)=>sum+w, 0);
    const available=wrap.clientWidth-1;
    const extra=available-totalNatural;
    if(extra<=1) return;

    const perColumn=extra/visibleHeaders.length;
    visibleHeaders.forEach((th, i)=>{ th.style.width=`${natural[i]+perColumn}px`; });
    table.classList.add("rep-table-stretched");
  }

  function scheduleRepTableColumnSync(){
    requestAnimationFrame(syncRepTableColumnWidths);
  }

  function renderRepTableRows(rows=repTableRows){
    const tbody=el("rep-table-body");
    if(!tbody) return;
    const chamber=getChamber();
    const congress=parseInt(repTableCongress ?? getCongress(), 10);
    const showNetWorth=updateRepTableNetWorthColumn(rows);
    const showBills=updateRepTableBillsColumns(rows);
    updateRepTableGeoHeader(chamber);
    updateRepTableSortHeaders();
    if(!showNetWorth && repTableSort.key==="networth"){
      repTableSort={ key:"name", dir:"asc" };
      updateRepTableSortHeaders();
    }
    if(!showBills && (repTableSort.key==="billsSponsored" || repTableSort.key==="billsCosponsored")){
      repTableSort={ key:"name", dir:"asc" };
      updateRepTableSortHeaders();
    }
    const table=el("rep-table-modal")?.querySelector(".rep-table");
    const fullPartyNames=Number.isFinite(congress) && !usesRepTablePartyAbbreviations(congress);
    if(table) table.classList.toggle("rep-table-full-party-names", fullPartyNames);
    if(fullPartyNames && table){
      table.classList.remove("rep-table-stretched");
      table.querySelectorAll("thead th").forEach((th)=>{ th.style.width=""; });
    }
    const totals=summarizeRepTableRows(rows, congress);
    const partyEl=el("rep-table-totals-party");
    const genderEl=el("rep-table-totals-gender");
    const ageEl=el("rep-table-totals-age");
    const netWorthEl=el("rep-table-totals-networth");
    const sponsoredEl=el("rep-table-totals-sponsored");
    const cosponsoredEl=el("rep-table-totals-cosponsored");
    if(partyEl) partyEl.textContent=totals.party;
    if(genderEl) genderEl.textContent=totals.gender;
    if(ageEl) ageEl.textContent=totals.age;
    if(netWorthEl) netWorthEl.textContent=showNetWorth ? totals.networth : "";
    if(sponsoredEl) sponsoredEl.textContent=showBills ? totals.billsSponsored : "";
    if(cosponsoredEl) cosponsoredEl.textContent=showBills ? totals.billsCosponsored : "";
    const sorted=sortRepTableRows(rows);
    tbody.innerHTML=sorted.map((rep)=>`
      <tr data-bioguide-id="${escapeHtml(rep.bioguideId||"")}">
        <td>
          <div class="rep-table-name-cell">
            ${renderRepTableVoteControls(rep)}
            <span class="rep-table-name-text">${escapeHtml(rep.name)}</span>
          </div>
        </td>
        <td>${escapeHtml(
          chamber==="senate"
            ? formatRepTableState(rep.state)
            : formatRepTableDistrict(rep.state, rep.district)
        )}</td>
        <td class="rep-table-party-col">${escapeHtml(rep.party||"—")}</td>
        <td>${escapeHtml(rep.gender||"—")}</td>
        <td>${escapeHtml(
          rep.age===undefined||rep.age===null||rep.age==="" ? "—" : String(rep.age)
        )}</td>
        <td class="rep-table-networth-col">${escapeHtml(formatRepTableNetWorth(rep.networth))}</td>
        <td class="rep-table-bills-col">${escapeHtml(formatRepTableBillCount(rep.billsSponsored))}</td>
        <td class="rep-table-bills-col">${escapeHtml(formatRepTableBillCount(rep.billsCosponsored))}</td>
      </tr>
    `).join("");
    scheduleRepTableColumnSync();
  }

  function setRepTableSort(key){
    if(!key) return;
    if(repTableSort.key===key){
      repTableSort={ key, dir: repTableSort.dir==="asc" ? "desc" : "asc" };
    }else{
      repTableSort={ key, dir: "asc" };
    }
    renderRepTableRows(repTableRows);
  }

  function getCongressOptionList(){
    const select=el("congress-select");
    if(!select) return [];
    return [...select.options].map((option)=>({
      value:option.value,
      label:option.textContent.trim(),
    }));
  }

  function getRepTableCongressIndex(congress){
    return getCongressOptionList().findIndex((option)=>String(option.value)===String(congress));
  }

  function updateRepTableTitle(congress){
    const titleEl=el("rep-table-title");
    if(!titleEl) return;
    const { chamberLabel }=getMapFilterLabels();
    const congressLabel=getCongressOptionList().find((option)=>String(option.value)===String(congress))?.label || congress;
    const partyPart=selectedMapPartyKey ? ` · ${selectedMapPartyLabel||"Party"}` : "";
    titleEl.textContent=`${chamberLabel} · ${congressLabel}${partyPart}`;
  }

  function updateRepTableNavButtons(congress){
    const list=getCongressOptionList();
    const idx=getRepTableCongressIndex(congress);
    const prevBtn=el("rep-table-prev");
    const nextBtn=el("rep-table-next");
    if(prevBtn) prevBtn.disabled=idx<0||idx>=list.length-1;
    if(nextBtn) nextBtn.disabled=idx<=0;
  }

  function closeRepTable(){
    resetRepTableLayout();
    el("members-section")?.classList.remove("visible");
    setMembersButtonActive(false);
    scheduleNotifyParentHeight();
  }

  function seatsForChamber(chamber, seatsHouse=mapSeatsHouse, seatsSenate=mapSeatsSenate){
    if(chamber==="senate") return seatsSenate;
    return seatsHouse;
  }

  function membersForChamber(chamber, membersHouse=mapMembersHouse, membersSenate=mapMembersSenate){
    if(chamber==="senate") return membersSenate;
    return membersHouse;
  }

  function uniqueRepTableMemberCount(rows){
    const ids=new Set();
    (rows||[]).forEach((row)=>{
      const bid=String(row?.bioguideId||"").trim().toUpperCase();
      if(bid) ids.add(bid);
    });
    return ids.size;
  }

  function formatRepTableStatus(memberCount, seats){
    if(seats==null || seats==="") return `${memberCount} Members`;
    return `${memberCount} Members for ${seats} Seats`;
  }

  async function loadRepTableForCongress(congress){
    const statusEl=el("rep-table-status");
    const tableBtn=el("rep-table-btn");
    const prevBtn=el("rep-table-prev");
    const nextBtn=el("rep-table-next");
    if(!statusEl) return;

    const chamber=getChamber();
    repTableCongress=String(congress);
    updateRepTableTitle(congress);
    updateRepTableNavButtons(congress);
    // Keep the current rows visible while loading so the modal does not shrink.

    if(!congress||!chamber){
      repTableRows=[];
      renderRepTableRows();
      statusEl.textContent="Select a chamber and congress term first.";
      if(prevBtn) prevBtn.disabled=true;
      if(nextBtn) nextBtn.disabled=true;
      return;
    }

    // Prefer in-memory map rows (already filtered by chamber/term/party) over a second fetch.
    const useCached=String(getCongress())===String(congress);
    if(useCached){
      repTableRows=buildRepTableRowsFromLoadedReps();
      renderRepTableRows();
      const filteredCount=uniqueRepTableMemberCount(repTableRows);
      if(selectedMapPartyKey){
        statusEl.textContent=`${filteredCount} Members`;
      }else{
        const uniqueMembers=membersForChamber(chamber);
        statusEl.textContent=formatRepTableStatus(
          Number.isFinite(Number(uniqueMembers)) && Number(uniqueMembers)>0
            ? Number(uniqueMembers)
            : filteredCount,
          seatsForChamber(chamber)
        );
      }
      return;
    }

    statusEl.textContent="Loading representatives...";
    if(tableBtn) tableBtn.disabled=true;
    if(prevBtn) prevBtn.disabled=true;
    if(nextBtn) nextBtn.disabled=true;

    try{
      const res=await fetch(`${REPS_API}/reps/map?congress=${encodeURIComponent(congress)}&chamber=${encodeURIComponent(chamber)}`);
      const data=await res.json().catch(()=>({}));
      if(!res.ok) throw new Error(data.error||"Failed to load representatives.");
      const raw=Array.isArray(data)?data:(data.data||[]);
      if(String(getCongress())===String(congress)){
        mapSeatsHouse=data.seatsHouse ?? mapSeatsHouse;
        mapSeatsSenate=data.seatsSenate ?? mapSeatsSenate;
        mapMembersHouse=data.membersHouse ?? mapMembersHouse;
        mapMembersSenate=data.membersSenate ?? mapMembersSenate;
        if(Array.isArray(data.partyHouse)) mapPartyHouse=data.partyHouse;
        if(Array.isArray(data.partySenate)) mapPartySenate=data.partySenate;
        syncMapTally();
      }
      repTableRows=buildRepTableRows(raw);
      renderRepTableRows();
      const filteredCount=uniqueRepTableMemberCount(repTableRows);
      if(selectedMapPartyKey){
        statusEl.textContent=`${filteredCount} Members`;
      }else{
        const uniqueMembers=membersForChamber(
          chamber,
          data.membersHouse,
          data.membersSenate
        );
        statusEl.textContent=formatRepTableStatus(
          Number.isFinite(Number(uniqueMembers)) && Number(uniqueMembers)>0
            ? Number(uniqueMembers)
            : filteredCount,
          seatsForChamber(chamber, data.seatsHouse, data.seatsSenate)
        );
      }
    }catch(error){
      statusEl.textContent=error.message||"Failed to load representatives.";
    }finally{
      if(tableBtn) tableBtn.disabled=false;
      updateRepTableNavButtons(repTableCongress);
    }
  }

  async function shiftRepTableCongress(indexDelta){
    const list=getCongressOptionList();
    const idx=getRepTableCongressIndex(getCongress());
    const target=list[idx+indexDelta];
    if(!target) return;
    const select=el("congress-select");
    if(select){
      select.value=target.value;
      refreshCustomSelect(select);
    }
    if(isZoomed) zoomOut();
    await loadData();
    if(isMembersSectionOpen()) await loadRepTableForCongress(getCongress());
  }

  async function openRepTable({ scroll=true }={}){
    const section=el("members-section");
    if(!section) return;

    closeRepCard();
    resetRepTableLayout();
    section.classList.add("visible");
    setMembersButtonActive(true);
    // Always mirror the Term / Chamber / Party filters.
    await loadRepTableForCongress(getCongress());
    if(scroll) scrollMembersSectionIntoView();
  }

  function initRepTable(){
    const section=el("members-section");
    const modal=el("rep-table-modal");
    // Members table stays open; no Close control.
    if(!section||!modal) return;

    // Open by default; loadData fills rows once map data arrives.
    section.classList.add("visible");
    setMembersButtonActive(true);

    modal.querySelectorAll(".rep-table th.rep-table-sortable").forEach((th)=>{
      const activate=()=>setRepTableSort(th.getAttribute("data-sort"));
      th.addEventListener("click",(event)=>{
        event.preventDefault();
        activate();
      });
      th.addEventListener("keydown",(event)=>{
        if(event.key!=="Enter" && event.key!==" ") return;
        event.preventDefault();
        activate();
      });
    });

    const tableBody=el("rep-table-body");
    tableBody?.addEventListener("click",(event)=>{
      const voteBtn=event.target.closest(".rep-table-vote-btn[data-vote]");
      if(voteBtn && tableBody.contains(voteBtn)){
        event.preventDefault();
        event.stopPropagation();
        const vote=voteBtn.getAttribute("data-vote");
        if(vote!=="up" && vote!=="down") return;
        const row=voteBtn.closest("tr[data-bioguide-id]");
        const bioguideId=(row?.getAttribute("data-bioguide-id")||"").trim();
        if(!bioguideId) return;
        const name=(row.querySelector(".rep-table-name-text")?.textContent||"").trim();
        const fromAll=allReps.find((r)=>r.bioguideId===bioguideId);
        const fromTable=repTableRows.find((r)=>r.bioguideId===bioguideId);
        submitRepVote(vote, {
          bioguideId,
          name:fromAll?.name || fromTable?.name || name,
          state:fromAll?.state || fromTable?.state || "",
        });
        return;
      }

      const row=event.target.closest("tr[data-bioguide-id]");
      if(!row || !tableBody.contains(row)) return;
      // Ignore interactive controls inside the row (links, etc.).
      if(event.target.closest("a,button,input,textarea,select,label")) return;
      const bioguideId=(row.getAttribute("data-bioguide-id")||"").trim();
      const rep=repFromMembersTableRow(bioguideId);
      if(!rep) return;
      openRepCard(rep, { popup:true, scroll:false });
    });

    el("rep-table-prev")?.addEventListener("click",(event)=>{
      event.preventDefault();
      shiftRepTableCongress(1);
    });

    el("rep-table-next")?.addEventListener("click",(event)=>{
      event.preventDefault();
      shiftRepTableCongress(-1);
    });

    const onWindowResize=()=>{
      if(!isMembersSectionOpen()) return;
      scheduleRepTableColumnSync();
    };
    window.addEventListener("resize", onWindowResize);
    addCleanup(()=>window.removeEventListener("resize", onWindowResize));

    function onRepTableKeydown(event){
      if(isRepCardPopupOpen()){
        if(event.key==="Escape") closeRepCard();
        return;
      }
      if(!isMembersSectionOpen()) return;
      if(event.key==="Escape") closeRepTable();
      else if(event.key==="ArrowLeft") shiftRepTableCongress(1);
      else if(event.key==="ArrowRight") shiftRepTableCongress(-1);
    }

    document.addEventListener("keydown", onRepTableKeydown);
    addCleanup(()=>document.removeEventListener("keydown", onRepTableKeydown));
  }

  let ageAveragesCache = null;
  let ageChartRequestId = 0;

  function congressStartYear(congress){
    const n=Number(congress);
    if(!Number.isFinite(n)) return null;
    return 1789+(n-1)*2;
  }

  function positionChartTooltip(tip, host, event){
    const pad=8;
    const offset=12;
    const tipNode=tip.node();
    if(!tipNode||!host) return;
    const hostWidth=host.clientWidth||0;
    const hostHeight=host.clientHeight||0;
    const tipWidth=tipNode.offsetWidth||0;
    const tipHeight=tipNode.offsetHeight||0;
    let left=event.offsetX+offset;
    let top=event.offsetY-offset;
    if(left+tipWidth+pad>hostWidth){
      left=event.offsetX-tipWidth-offset;
    }
    left=Math.max(pad, Math.min(left, Math.max(pad, hostWidth-tipWidth-pad)));
    if(top+tipHeight+pad>hostHeight){
      top=event.offsetY-tipHeight-offset;
    }
    top=Math.max(pad, Math.min(top, Math.max(pad, hostHeight-tipHeight-pad)));
    tip.style("left", `${Math.round(left)}px`).style("top", `${Math.round(top)}px`);
  }

  function resetChartModalLayout(modalId){
    const modal=el(modalId);
    if(!modal) return;
    modal.classList.remove("age-chart-modal-floating","age-chart-modal-dragging","age-chart-modal-resizing");
    modal.style.width="";
    modal.style.height="";
    modal.style.left="";
    modal.style.top="";
    document.body.classList.remove("age-chart-modal-interacting","age-chart-modal-dragging","age-chart-modal-resizing");
  }

  function resetAgeChartModalLayout(){
    resetChartModalLayout("age-chart-modal");
  }

  function resetGenderChartModalLayout(){
    resetChartModalLayout("gender-chart-modal");
  }

  function closeAgeChart(){
    resetAgeChartModalLayout();
    const overlay=el("age-chart-overlay");
    if(overlay) overlay.classList.add("hidden");
  }

  function getChartChamber(selectId){
    const value=el(selectId)?.value;
    return value==="senate" || value==="house" ? value : getChamber();
  }

  function chartChamberPeopleLabel(chamber){
    return chamber==="senate" ? "Senators" : "Representatives";
  }

  function syncChartChamberSelect(selectId){
    const select=el(selectId);
    if(!select) return getChamber();
    const chamber=getChamber();
    if(select.value!==chamber) select.value=chamber;
    return select.value==="senate" ? "senate" : "house";
  }

  function updateAgeChartTitle(){
    const titleEl=el("age-chart-title");
    if(!titleEl) return;
    const chamber=getChartChamber("age-chart-chamber");
    titleEl.textContent=`Average Age of ${chartChamberPeopleLabel(chamber)}`;
  }

  function renderAgeChart(averages){
    const host=el("age-chart");
    if(!host) return;
    host.innerHTML="";
    const rows=(averages||[])
      .map((row)=>{
        const seats=Number(row.seats);
        return {
          congress:Number(row.congress),
          averageAge:Number(row.averageAge),
          youngestAge:Number(row.youngestAge),
          oldestAge:Number(row.oldestAge),
          count:Number(row.count)||0,
          seats:Number.isFinite(seats) && seats>0 ? seats : null,
        };
      })
      .filter((row)=>Number.isFinite(row.congress) && Number.isFinite(row.averageAge))
      .sort((a,b)=>a.congress-b.congress);

    if(!rows.length){
      host.innerHTML=`<p class="age-chart-empty">No age data available for this chamber.</p>`;
      return;
    }

    const wrap=el("age-chart-wrap");
    const margin={ top:16, right:14, bottom:62, left:44 };
    const width=Math.max(280, wrap?.clientWidth||720);
    const height=Math.max(240, wrap?.clientHeight||360);
    const currentCongress=Number(getCongress());

    const svg=d3.select(host)
      .append("svg")
      .attr("viewBox",`0 0 ${width} ${height}`)
      .attr("width", width)
      .attr("height", height)
      .attr("role","img")
      .attr("aria-label","Bar chart of average age by congress");

    const x=d3.scaleBand()
      .domain(rows.map((d)=>d.congress))
      .range([margin.left, width-margin.right])
      .paddingInner(0.12)
      .paddingOuter(0.02);

    const yMin=Math.max(0, Math.floor((d3.min(rows,(d)=>d.averageAge)||0)-2));
    const yMax=Math.ceil((d3.max(rows,(d)=>d.averageAge)||0)+2);
    const y=d3.scaleLinear()
      .domain([yMin, yMax])
      .nice()
      .range([height-margin.bottom, margin.top]);

    svg.append("g")
      .attr("class","age-chart-grid")
      .attr("transform",`translate(${margin.left},0)`)
      .call(d3.axisLeft(y).ticks(6).tickSize(-(width-margin.left-margin.right)).tickFormat(""))
      .call((g)=>g.select(".domain").remove())
      .call((g)=>g.selectAll("line").attr("stroke","#ece8e2"));

    svg.append("g")
      .attr("class","age-chart-axis age-chart-axis-y")
      .attr("transform",`translate(${margin.left},0)`)
      .call(d3.axisLeft(y).ticks(6).tickFormat((d)=>String(d)))
      .call((g)=>g.select(".domain").attr("stroke","#d8d2ca"))
      .call((g)=>g.selectAll("text").attr("fill","#67768f").attr("font-size",11));

    const xTicks=rows
      .map((d)=>d.congress)
      .filter((c)=>c===rows[0].congress || c===rows[rows.length-1].congress || c%10===0);

    const xAxis=svg.append("g")
      .attr("class","age-chart-axis age-chart-axis-x")
      .attr("transform",`translate(0,${height-margin.bottom})`)
      .call(d3.axisBottom(x).tickValues(xTicks).tickFormat(()=>""))
      .call((g)=>g.select(".domain").attr("stroke","#d8d2ca"));

    xAxis.selectAll(".tick").each(function(d){
      const tick=d3.select(this);
      tick.append("text")
        .attr("y", 8)
        .attr("dy", "0.71em")
        .attr("fill", "#67768f")
        .attr("font-size", 11)
        .attr("text-anchor", "middle")
        .text(String(d));
      const showYear=d%10===0 || d===rows[0].congress || d===rows[rows.length-1].congress;
      if(showYear){
        const year=congressStartYear(d);
        if(year!=null){
          tick.append("text")
            .attr("y", 8)
            .attr("dy", "1.95em")
            .attr("fill", "#8a93a3")
            .attr("font-size", 10)
            .attr("text-anchor", "middle")
            .text(String(year));
        }
      }
    });

    svg.append("text")
      .attr("class","age-chart-axis-label")
      .attr("x", width/2)
      .attr("y", height-8)
      .attr("text-anchor","middle")
      .text("Congress");

    svg.append("text")
      .attr("class","age-chart-axis-label")
      .attr("transform",`translate(14 ${(margin.top+height-margin.bottom)/2}) rotate(-90)`)
      .attr("text-anchor","middle")
      .text("Average age");

    const tip=d3.select(host)
      .append("div")
      .attr("class","age-chart-tooltip")
      .style("opacity",0);

    svg.append("g")
      .selectAll("rect")
      .data(rows)
      .join("rect")
      .attr("class",(d)=>d.congress===currentCongress ? "age-chart-bar is-current" : "age-chart-bar")
      .attr("x",(d)=>x(d.congress))
      .attr("y",(d)=>y(d.averageAge))
      .attr("width", x.bandwidth())
      .attr("height",(d)=>Math.max(0, y(yMin)-y(d.averageAge)))
      .attr("rx", 1.5)
      .on("mousemove",(event,d)=>{
        const year=congressStartYear(d.congress);
        const lines=[
          `<strong>${ordinal(d.congress)} Congress</strong>`+(year!=null ? ` · ${year}` : ""),
          `Average: ${d.averageAge} years`,
        ];
        if(Number.isFinite(d.youngestAge) && d.youngestAge>0){
          lines.push(`Youngest: ${d.youngestAge} years`);
        }
        if(Number.isFinite(d.oldestAge) && d.oldestAge>0){
          lines.push(`Oldest: ${d.oldestAge} years`);
        }
        const seatsLabel=d.seats!=null ? `Seats ${d.seats}` : "";
        lines.push(
          `<div class="age-chart-tooltip-footer">`+
          `<span>${d.count} Members</span>`+
          `<span>${seatsLabel}</span>`+
          `</div>`
        );
        tip.style("opacity",1).html(lines.join("<br>"));
        positionChartTooltip(tip, host, event);
      })
      .on("mouseleave",()=>tip.style("opacity",0));
  }

  async function loadAgeChart(){
    const statusEl=el("age-chart-status");
    const btn=el("age-chart-btn");
    if(!statusEl) return;
    const requestId=++ageChartRequestId;
    const chamber=getChartChamber("age-chart-chamber");
    updateAgeChartTitle();
    statusEl.textContent="Loading average ages...";
    if(btn) btn.disabled=true;

    try{
      let averages=null;
      if(ageAveragesCache?.[chamber]){
        averages=ageAveragesCache[chamber];
      }else{
        const res=await fetch(`${REPS_API}/reps/age/averages?chamber=${encodeURIComponent(chamber)}`);
        const data=await res.json().catch(()=>({}));
        if(requestId!==ageChartRequestId) return;
        if(!res.ok) throw new Error(data.error||"Failed to load average ages.");
        averages=Array.isArray(data.averages) ? data.averages : [];
        ageAveragesCache={ ...(ageAveragesCache||{}), [chamber]: averages };
      }
      if(requestId!==ageChartRequestId) return;
      await new Promise((resolve)=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
      if(requestId!==ageChartRequestId) return;
      renderAgeChart(averages);
      statusEl.textContent=averages.length ? "" : "No age data available.";
    }catch(error){
      if(requestId!==ageChartRequestId) return;
      const chartEl=el("age-chart");
      if(chartEl) chartEl.innerHTML="";
      statusEl.textContent=error.message||"Failed to load average ages.";
    }finally{
      if(requestId===ageChartRequestId && btn) btn.disabled=false;
    }
  }

  async function openAgeChart(){
    const overlay=el("age-chart-overlay");
    if(!overlay) return;
    resetAgeChartModalLayout();
    syncChartChamberSelect("age-chart-chamber");
    overlay.classList.remove("hidden");
    await loadAgeChart();
  }

  function initChartModalDragResize(modal, resizeHandleId, onRedraw){
    const header=modal.querySelector(".age-chart-header");
    const resizeHandle=el(resizeHandleId);
    if(!header||!resizeHandle) return;

    const MIN_WIDTH=420;
    const MIN_HEIGHT=320;
    const VIEWPORT_PAD=12;
    let dragState=null;
    let resizeState=null;

    function viewportLimits(){
      return {
        maxWidth:Math.max(MIN_WIDTH, window.innerWidth-VIEWPORT_PAD*2),
        maxHeight:Math.max(MIN_HEIGHT, window.innerHeight-VIEWPORT_PAD*2),
      };
    }

    function ensureFloatingModal(){
      if(modal.classList.contains("age-chart-modal-floating")) return;
      const rect=modal.getBoundingClientRect();
      modal.classList.add("age-chart-modal-floating");
      modal.style.width=`${Math.round(rect.width)}px`;
      modal.style.height=`${Math.round(rect.height)}px`;
      modal.style.left=`${Math.round(rect.left)}px`;
      modal.style.top=`${Math.round(rect.top)}px`;
    }

    function clampModalPosition(left, top, width){
      const minVisible=80;
      return {
        left:Math.min(window.innerWidth-minVisible, Math.max(minVisible-width, left)),
        top:Math.min(window.innerHeight-minVisible, Math.max(VIEWPORT_PAD, top)),
      };
    }

    function endInteraction(){
      if(!dragState && !resizeState) return;
      const wasResizing=!!resizeState;
      dragState=null;
      resizeState=null;
      modal.classList.remove("age-chart-modal-dragging","age-chart-modal-resizing");
      document.body.classList.remove("age-chart-modal-interacting","age-chart-modal-dragging","age-chart-modal-resizing");
      if(wasResizing && onRedraw) onRedraw();
    }

    function onMouseMove(event){
      if(dragState){
        const nextLeft=dragState.origLeft+(event.clientX-dragState.startX);
        const nextTop=dragState.origTop+(event.clientY-dragState.startY);
        const clamped=clampModalPosition(nextLeft, nextTop, dragState.width);
        modal.style.left=`${Math.round(clamped.left)}px`;
        modal.style.top=`${Math.round(clamped.top)}px`;
      }
      if(resizeState){
        const { maxWidth, maxHeight }=viewportLimits();
        const nextWidth=Math.min(maxWidth, Math.max(MIN_WIDTH, resizeState.origWidth+(event.clientX-resizeState.startX)));
        const nextHeight=Math.min(maxHeight, Math.max(MIN_HEIGHT, resizeState.origHeight+(event.clientY-resizeState.startY)));
        modal.style.width=`${Math.round(nextWidth)}px`;
        modal.style.height=`${Math.round(nextHeight)}px`;
        if(onRedraw) onRedraw();
      }
    }

    header.addEventListener("mousedown",(event)=>{
      if(event.button!==0) return;
      if(event.target.closest("button, select, label, .age-chart-header-left")) return;
      event.preventDefault();
      ensureFloatingModal();
      const rect=modal.getBoundingClientRect();
      dragState={
        startX:event.clientX,
        startY:event.clientY,
        origLeft:rect.left,
        origTop:rect.top,
        width:rect.width,
      };
      modal.classList.add("age-chart-modal-dragging");
      document.body.classList.add("age-chart-modal-interacting","age-chart-modal-dragging");
    });

    resizeHandle.addEventListener("mousedown",(event)=>{
      if(event.button!==0) return;
      event.preventDefault();
      event.stopPropagation();
      ensureFloatingModal();
      const rect=modal.getBoundingClientRect();
      resizeState={
        startX:event.clientX,
        startY:event.clientY,
        origWidth:rect.width,
        origHeight:rect.height,
      };
      modal.classList.add("age-chart-modal-resizing");
      document.body.classList.add("age-chart-modal-interacting","age-chart-modal-resizing");
    });

    document.addEventListener("mousemove", onMouseMove);
    document.addEventListener("mouseup", endInteraction);
    addCleanup(()=>{
      document.removeEventListener("mousemove", onMouseMove);
      document.removeEventListener("mouseup", endInteraction);
      endInteraction();
    });
  }

  function initAgeChart(){
    const btn=el("age-chart-btn");
    const overlay=el("age-chart-overlay");
    const closeBtn=el("age-chart-close");
    const modal=el("age-chart-modal");
    const chamberSelect=el("age-chart-chamber");
    if(!btn||!overlay||!modal) return;

    initChartModalDragResize(modal, "age-chart-resize-handle", ()=>{
      const chamber=getChartChamber("age-chart-chamber");
      if(ageAveragesCache?.[chamber]) renderAgeChart(ageAveragesCache[chamber]);
    });

    chamberSelect?.addEventListener("change",()=>{
      loadAgeChart();
    });
    chamberSelect?.addEventListener("mousedown",(event)=>event.stopPropagation());
    chamberSelect?.addEventListener("click",(event)=>event.stopPropagation());

    btn.addEventListener("click",(event)=>{
      event.preventDefault();
      openAgeChart();
    });
    closeBtn?.addEventListener("click",(event)=>{
      event.preventDefault();
      closeAgeChart();
    });
    overlay.addEventListener("click",(event)=>{
      if(event.target===overlay) closeAgeChart();
    });
    modal.addEventListener("click",(event)=>event.stopPropagation());

    function onAgeChartKeydown(event){
      if(overlay.classList.contains("hidden")) return;
      if(event.key==="Escape") closeAgeChart();
    }
    document.addEventListener("keydown", onAgeChartKeydown);
    addCleanup(()=>document.removeEventListener("keydown", onAgeChartKeydown));

    const onResize=()=>{
      if(overlay.classList.contains("hidden")) return;
      const chamber=getChartChamber("age-chart-chamber");
      if(ageAveragesCache?.[chamber]) renderAgeChart(ageAveragesCache[chamber]);
    };
    window.addEventListener("resize", onResize);
    addCleanup(()=>window.removeEventListener("resize", onResize));
  }

  let genderCountsCache = null;
  let genderChartRequestId = 0;

  function closeGenderChart(){
    resetGenderChartModalLayout();
    const overlay=el("gender-chart-overlay");
    if(overlay) overlay.classList.add("hidden");
  }

  function updateGenderChartTitle(){
    const titleEl=el("gender-chart-title");
    if(!titleEl) return;
    const chamber=getChartChamber("gender-chart-chamber");
    titleEl.textContent=`Gender of ${chartChamberPeopleLabel(chamber)}`;
  }

  function renderGenderChart(counts){
    const host=el("gender-chart");
    if(!host) return;
    host.innerHTML="";
    const rows=(counts||[])
      .map((row)=>{
        const seats=Number(row.seats);
        return {
          congress:Number(row.congress),
          male:Number(row.male)||0,
          female:Number(row.female)||0,
          seats:Number.isFinite(seats) && seats>0 ? seats : null,
        };
      })
      .filter((row)=>Number.isFinite(row.congress) && (row.male>0 || row.female>0))
      .sort((a,b)=>a.congress-b.congress);

    if(!rows.length){
      host.innerHTML=`<p class="age-chart-empty">No gender data available for this chamber.</p>`;
      return;
    }

    const wrap=el("gender-chart-wrap");
    const margin={ top:16, right:14, bottom:62, left:48 };
    const genders=["male","female"];
    const width=Math.max(280, wrap?.clientWidth||720);
    const height=Math.max(240, wrap?.clientHeight||360);
    const currentCongress=Number(getCongress());

    const svg=d3.select(host)
      .append("svg")
      .attr("viewBox",`0 0 ${width} ${height}`)
      .attr("width", width)
      .attr("height", height)
      .attr("role","img")
      .attr("aria-label","Stacked bar chart of male and female members by congress");

    const x=d3.scaleBand()
      .domain(rows.map((d)=>d.congress))
      .range([margin.left, width-margin.right])
      .paddingInner(0.15)
      .paddingOuter(0.04);

    const yMax=Math.max(1, d3.max(rows,(d)=>d.male+d.female)||0);
    const y=d3.scaleLinear()
      .domain([0, yMax])
      .nice()
      .range([height-margin.bottom, margin.top]);

    const color=d3.scaleOrdinal()
      .domain(genders)
      .range([GENDER_COLOR_MALE, GENDER_COLOR_FEMALE]);

    svg.append("g")
      .attr("class","age-chart-grid")
      .attr("transform",`translate(${margin.left},0)`)
      .call(d3.axisLeft(y).ticks(6).tickSize(-(width-margin.left-margin.right)).tickFormat(""))
      .call((g)=>g.select(".domain").remove())
      .call((g)=>g.selectAll("line").attr("stroke","#ece8e2"));

    svg.append("g")
      .attr("class","age-chart-axis age-chart-axis-y")
      .attr("transform",`translate(${margin.left},0)`)
      .call(d3.axisLeft(y).ticks(6).tickFormat((d)=>String(d)))
      .call((g)=>g.select(".domain").attr("stroke","#d8d2ca"))
      .call((g)=>g.selectAll("text").attr("fill","#67768f").attr("font-size",11));

    const xTicks=rows
      .map((d)=>d.congress)
      .filter((c)=>c===rows[0].congress || c===rows[rows.length-1].congress || c%10===0);

    const xAxis=svg.append("g")
      .attr("class","age-chart-axis age-chart-axis-x")
      .attr("transform",`translate(0,${height-margin.bottom})`)
      .call(d3.axisBottom(x).tickValues(xTicks).tickFormat(()=>""))
      .call((g)=>g.select(".domain").attr("stroke","#d8d2ca"));

    xAxis.selectAll(".tick").each(function(d){
      const tick=d3.select(this);
      tick.append("text")
        .attr("y", 8)
        .attr("dy", "0.71em")
        .attr("fill", "#67768f")
        .attr("font-size", 11)
        .attr("text-anchor", "middle")
        .text(String(d));
      const showYear=d%10===0 || d===rows[0].congress || d===rows[rows.length-1].congress;
      if(showYear){
        const year=congressStartYear(d);
        if(year!=null){
          tick.append("text")
            .attr("y", 8)
            .attr("dy", "1.95em")
            .attr("fill", "#8a93a3")
            .attr("font-size", 10)
            .attr("text-anchor", "middle")
            .text(String(year));
        }
      }
    });

    svg.append("text")
      .attr("class","age-chart-axis-label")
      .attr("x", width/2)
      .attr("y", height-8)
      .attr("text-anchor","middle")
      .text("Congress");

    svg.append("text")
      .attr("class","age-chart-axis-label")
      .attr("transform",`translate(14 ${(margin.top+height-margin.bottom)/2}) rotate(-90)`)
      .attr("text-anchor","middle")
      .text("Members");

    const tip=d3.select(host)
      .append("div")
      .attr("class","age-chart-tooltip")
      .style("opacity",0);

    const stackSeries=d3.stack()
      .keys(genders)
      .order(d3.stackOrderNone)
      .offset(d3.stackOffsetNone)(rows);

    svg.append("g")
      .selectAll("g")
      .data(stackSeries)
      .join("g")
      .attr("fill",(d)=>color(d.key))
      .selectAll("rect")
      .data((d)=>d.map((point)=>({
        key:d.key,
        congress:point.data.congress,
        male:point.data.male,
        female:point.data.female,
        seats:point.data.seats,
        y0:point[0],
        y1:point[1],
      })))
      .join("rect")
      .attr("class",(d)=>d.congress===currentCongress ? "gender-chart-bar is-current" : "gender-chart-bar")
      .attr("x",(d)=>x(d.congress))
      .attr("y",(d)=>y(d.y1))
      .attr("width", x.bandwidth())
      .attr("height",(d)=>Math.max(0, y(d.y0)-y(d.y1)))
      .on("mousemove",(event,d)=>{
        const year=congressStartYear(d.congress);
        const genderLines=[
          { label:"Male", count:d.male, color:GENDER_COLOR_MALE },
          { label:"Female", count:d.female, color:GENDER_COLOR_FEMALE },
        ]
          .filter((entry)=>entry.count>0)
          .map((entry)=> (
            `<span class="party-chart-tooltip-party">`+
            `<span class="party-chart-tooltip-count">${entry.count}</span>`+
            `<span class="party-chart-legend-swatch" style="background:${escapeHtml(entry.color)}"></span>`+
            `<span class="party-chart-tooltip-party-name" style="color:${escapeHtml(entry.color)}">${escapeHtml(entry.label)}</span>`+
            `</span>`
          ))
          .join("");
        const seatsLabel=d.seats!=null ? `Seats ${d.seats}` : "";
        tip.style("opacity",1)
          .html(
            `<strong>${ordinal(d.congress)} Congress</strong>`+
            (year!=null ? ` · ${year}` : "")+
            `<div class="party-chart-tooltip-parties">${genderLines}</div>`+
            `<div class="party-chart-tooltip-footer">`+
            `<span>${d.male+d.female} Members</span>`+
            `<span>${seatsLabel}</span>`+
            `</div>`
          );
        positionChartTooltip(tip, host, event);
      })
      .on("mouseleave",()=>tip.style("opacity",0));
  }

  async function loadGenderChart(){
    const statusEl=el("gender-chart-status");
    const btn=el("gender-chart-btn");
    if(!statusEl) return;
    const requestId=++genderChartRequestId;
    const chamber=getChartChamber("gender-chart-chamber");
    updateGenderChartTitle();
    statusEl.textContent="Loading gender counts...";
    if(btn) btn.disabled=true;

    try{
      let counts=null;
      if(genderCountsCache?.[chamber]){
        counts=genderCountsCache[chamber];
      }else{
        const res=await fetch(`${REPS_API}/reps/gender/counts?chamber=${encodeURIComponent(chamber)}`);
        const data=await res.json().catch(()=>({}));
        if(requestId!==genderChartRequestId) return;
        if(!res.ok) throw new Error(data.error||"Failed to load gender counts.");
        counts=Array.isArray(data.counts) ? data.counts : [];
        genderCountsCache={ ...(genderCountsCache||{}), [chamber]: counts };
      }
      if(requestId!==genderChartRequestId) return;
      await new Promise((resolve)=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
      if(requestId!==genderChartRequestId) return;
      renderGenderChart(counts);
      statusEl.textContent=counts.length ? "" : "No gender data available.";
    }catch(error){
      if(requestId!==genderChartRequestId) return;
      const chartEl=el("gender-chart");
      if(chartEl) chartEl.innerHTML="";
      statusEl.textContent=error.message||"Failed to load gender counts.";
    }finally{
      if(requestId===genderChartRequestId && btn) btn.disabled=false;
    }
  }

  async function openGenderChart(){
    const overlay=el("gender-chart-overlay");
    if(!overlay) return;
    resetGenderChartModalLayout();
    syncChartChamberSelect("gender-chart-chamber");
    overlay.classList.remove("hidden");
    await loadGenderChart();
  }

  function initGenderChart(){
    const btn=el("gender-chart-btn");
    const overlay=el("gender-chart-overlay");
    const closeBtn=el("gender-chart-close");
    const modal=el("gender-chart-modal");
    const chamberSelect=el("gender-chart-chamber");
    if(!btn||!overlay||!modal) return;

    initChartModalDragResize(modal, "gender-chart-resize-handle", ()=>{
      const chamber=getChartChamber("gender-chart-chamber");
      if(genderCountsCache?.[chamber]) renderGenderChart(genderCountsCache[chamber]);
    });

    chamberSelect?.addEventListener("change",()=>{
      loadGenderChart();
    });
    chamberSelect?.addEventListener("mousedown",(event)=>event.stopPropagation());
    chamberSelect?.addEventListener("click",(event)=>event.stopPropagation());

    btn.addEventListener("click",(event)=>{
      event.preventDefault();
      openGenderChart();
    });
    closeBtn?.addEventListener("click",(event)=>{
      event.preventDefault();
      closeGenderChart();
    });
    overlay.addEventListener("click",(event)=>{
      if(event.target===overlay) closeGenderChart();
    });
    modal.addEventListener("click",(event)=>event.stopPropagation());

    function onGenderChartKeydown(event){
      if(overlay.classList.contains("hidden")) return;
      if(event.key==="Escape") closeGenderChart();
    }
    document.addEventListener("keydown", onGenderChartKeydown);
    addCleanup(()=>document.removeEventListener("keydown", onGenderChartKeydown));

    const onResize=()=>{
      if(overlay.classList.contains("hidden")) return;
      const chamber=getChartChamber("gender-chart-chamber");
      if(genderCountsCache?.[chamber]) renderGenderChart(genderCountsCache[chamber]);
    };
    window.addEventListener("resize", onResize);
    addCleanup(()=>window.removeEventListener("resize", onResize));
  }

  let partyCountsCache = null;
  let partyChartRequestId = 0;

  function resetPartyChartModalLayout(){
    resetChartModalLayout("party-chart-modal");
  }

  function closePartyChart(){
    resetPartyChartModalLayout();
    const overlay=el("party-chart-overlay");
    if(overlay) overlay.classList.add("hidden");
  }

  function updatePartyChartTitle(){
    const titleEl=el("party-chart-title");
    if(!titleEl) return;
    const chamber=getChartChamber("party-chart-chamber");
    titleEl.textContent=`Party of ${chartChamberPeopleLabel(chamber)}`;
  }

  function renderPartyChart(counts){
    const host=el("party-chart");
    if(!host) return;
    host.innerHTML="";

    const rows=(counts||[])
      .map((row)=>{
        const congress=Number(row.congress);
        const seats=Number(row.seats);
        const members=Number(row.members);
        const parties={};
        (row.parties||[]).forEach((entry)=>{
          const name=String(entry?.party||"").trim();
          const count=Number(entry?.count)||0;
          if(!name || count<=0) return;
          parties[name]=(parties[name]||0)+count;
        });
        return {
          congress,
          parties,
          seats:Number.isFinite(seats) && seats>0 ? seats : null,
          members:Number.isFinite(members) && members>0 ? members : null,
        };
      })
      .filter((row)=>Number.isFinite(row.congress) && Object.keys(row.parties).length>0)
      .sort((a,b)=>a.congress-b.congress);

    if(!rows.length){
      host.innerHTML=`<p class="age-chart-empty">No party data available for this chamber.</p>`;
      return;
    }

    const partyTotals={};
    rows.forEach((row)=>{
      Object.entries(row.parties).forEach(([party, count])=>{
        partyTotals[party]=(partyTotals[party]||0)+count;
      });
    });
    const partyKeys=Object.keys(partyTotals).sort((a, b)=>{
      if(partyTotals[b]!==partyTotals[a]) return partyTotals[b]-partyTotals[a];
      return a.localeCompare(b);
    });

    const stackRows=rows.map((row)=>{
      const out={ congress:row.congress, total:0, seats:row.seats, members:row.members };
      partyKeys.forEach((party)=>{
        const count=row.parties[party]||0;
        out[party]=count;
        out.total+=count;
      });
      return out;
    });

    const wrap=el("party-chart-wrap");
    const margin={ top:16, right:14, bottom:62, left:48 };
    const width=Math.max(280, wrap?.clientWidth||720);
    const height=Math.max(240, wrap?.clientHeight||360);
    const currentCongress=Number(getCongress());

    const svg=d3.select(host)
      .append("svg")
      .attr("viewBox",`0 0 ${width} ${height}`)
      .attr("width", width)
      .attr("height", height)
      .attr("role","img")
      .attr("aria-label","Stacked bar chart of party membership by congress");

    const x=d3.scaleBand()
      .domain(stackRows.map((d)=>d.congress))
      .range([margin.left, width-margin.right])
      .paddingInner(0.15)
      .paddingOuter(0.04);

    const yMax=Math.max(1, d3.max(stackRows,(d)=>d.total)||0);
    const y=d3.scaleLinear()
      .domain([0, yMax])
      .nice()
      .range([height-margin.bottom, margin.top]);

    svg.append("g")
      .attr("class","age-chart-grid")
      .attr("transform",`translate(${margin.left},0)`)
      .call(d3.axisLeft(y).ticks(6).tickSize(-(width-margin.left-margin.right)).tickFormat(""))
      .call((g)=>g.select(".domain").remove())
      .call((g)=>g.selectAll("line").attr("stroke","#ece8e2"));

    svg.append("g")
      .attr("class","age-chart-axis age-chart-axis-y")
      .attr("transform",`translate(${margin.left},0)`)
      .call(d3.axisLeft(y).ticks(6).tickFormat((d)=>String(d)))
      .call((g)=>g.select(".domain").attr("stroke","#d8d2ca"))
      .call((g)=>g.selectAll("text").attr("fill","#67768f").attr("font-size",11));

    const xTicks=stackRows
      .map((d)=>d.congress)
      .filter((c)=>c===stackRows[0].congress || c===stackRows[stackRows.length-1].congress || c%10===0);

    const xAxis=svg.append("g")
      .attr("class","age-chart-axis age-chart-axis-x")
      .attr("transform",`translate(0,${height-margin.bottom})`)
      .call(d3.axisBottom(x).tickValues(xTicks).tickFormat(()=>""))
      .call((g)=>g.select(".domain").attr("stroke","#d8d2ca"));

    xAxis.selectAll(".tick").each(function(d){
      const tick=d3.select(this);
      tick.append("text")
        .attr("y", 8)
        .attr("dy", "0.71em")
        .attr("fill", "#67768f")
        .attr("font-size", 11)
        .attr("text-anchor", "middle")
        .text(String(d));
      const showYear=d%10===0 || d===stackRows[0].congress || d===stackRows[stackRows.length-1].congress;
      if(showYear){
        const year=congressStartYear(d);
        if(year!=null){
          tick.append("text")
            .attr("y", 8)
            .attr("dy", "1.95em")
            .attr("fill", "#8a93a3")
            .attr("font-size", 10)
            .attr("text-anchor", "middle")
            .text(String(year));
        }
      }
    });

    svg.append("text")
      .attr("class","age-chart-axis-label")
      .attr("x", width/2)
      .attr("y", height-8)
      .attr("text-anchor","middle")
      .text("Congress");

    svg.append("text")
      .attr("class","age-chart-axis-label")
      .attr("transform",`translate(14 ${(margin.top+height-margin.bottom)/2}) rotate(-90)`)
      .attr("text-anchor","middle")
      .text("Members");

    const tip=d3.select(host)
      .append("div")
      .attr("class","age-chart-tooltip")
      .style("opacity",0);

    const stackSeries=d3.stack()
      .keys(partyKeys)
      .order(d3.stackOrderNone)
      .offset(d3.stackOffsetNone)(stackRows);

    svg.append("g")
      .selectAll("g")
      .data(stackSeries)
      .join("g")
      .attr("fill",(d)=>partyColor(d.key))
      .selectAll("rect")
      .data((d)=>d.map((point)=>({
        key:d.key,
        congress:point.data.congress,
        total:point.data.total,
        members:point.data.members,
        seats:point.data.seats,
        parties:partyKeys
          .filter((party)=>point.data[party]>0)
          .map((party)=>({ party, count:point.data[party] })),
        y0:point[0],
        y1:point[1],
      })))
      .join("rect")
      .attr("class",(d)=>d.congress===currentCongress ? "party-chart-bar is-current" : "party-chart-bar")
      .attr("x",(d)=>x(d.congress))
      .attr("y",(d)=>y(d.y1))
      .attr("width", x.bandwidth())
      .attr("height",(d)=>Math.max(0, y(d.y0)-y(d.y1)))
      .on("mousemove",(event,d)=>{
        const year=congressStartYear(d.congress);
        const partyLines=(d.parties||[])
          .map((entry)=>{
            const color=partyColor(entry.party);
            return (
              `<span class="party-chart-tooltip-party">`+
              `<span class="party-chart-tooltip-count">${entry.count}</span>`+
              `<span class="party-chart-legend-swatch" style="background:${escapeHtml(color)}"></span>`+
              `<span class="party-chart-tooltip-party-name" style="color:${escapeHtml(color)}">${escapeHtml(entry.party)}</span>`+
              `</span>`
            );
          })
          .join("");
        const seatsLabel=d.seats!=null ? `Seats ${d.seats}` : "";
        const memberTotal=d.members!=null ? d.members : d.total;
        tip.style("opacity",1)
          .html(
            `<strong>${ordinal(d.congress)} Congress</strong>`+
            (year!=null ? ` · ${year}` : "")+
            `<div class="party-chart-tooltip-parties">${partyLines}</div>`+
            `<div class="party-chart-tooltip-footer">`+
            `<span>${memberTotal} Members</span>`+
            `<span>${seatsLabel}</span>`+
            `</div>`
          );
        positionChartTooltip(tip, host, event);
      })
      .on("mouseleave",()=>tip.style("opacity",0));
  }

  async function loadPartyChart(){
    const statusEl=el("party-chart-status");
    const btn=el("party-chart-btn");
    if(!statusEl) return;
    const requestId=++partyChartRequestId;
    const chamber=getChartChamber("party-chart-chamber");
    updatePartyChartTitle();
    statusEl.textContent="Loading party counts...";
    if(btn) btn.disabled=true;

    try{
      let counts=null;
      if(partyCountsCache?.[chamber]){
        counts=partyCountsCache[chamber];
      }else{
        const res=await fetch(`${REPS_API}/reps/party/counts?chamber=${encodeURIComponent(chamber)}`);
        const data=await res.json().catch(()=>({}));
        if(requestId!==partyChartRequestId) return;
        if(!res.ok) throw new Error(data.error||"Failed to load party counts.");
        counts=Array.isArray(data.counts) ? data.counts : [];
        partyCountsCache={ ...(partyCountsCache||{}), [chamber]: counts };
      }
      if(requestId!==partyChartRequestId) return;
      await new Promise((resolve)=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
      if(requestId!==partyChartRequestId) return;
      renderPartyChart(counts);
      statusEl.textContent=counts.length ? "" : "No party data available.";
    }catch(error){
      if(requestId!==partyChartRequestId) return;
      const chartEl=el("party-chart");
      if(chartEl) chartEl.innerHTML="";
      statusEl.textContent=error.message||"Failed to load party counts.";
    }finally{
      if(requestId===partyChartRequestId && btn) btn.disabled=false;
    }
  }

  async function openPartyChart(){
    const overlay=el("party-chart-overlay");
    if(!overlay) return;
    resetPartyChartModalLayout();
    syncChartChamberSelect("party-chart-chamber");
    overlay.classList.remove("hidden");
    await loadPartyChart();
  }

  function initPartyChart(){
    const btn=el("party-chart-btn");
    const overlay=el("party-chart-overlay");
    const closeBtn=el("party-chart-close");
    const modal=el("party-chart-modal");
    const chamberSelect=el("party-chart-chamber");
    if(!btn||!overlay||!modal) return;

    initChartModalDragResize(modal, "party-chart-resize-handle", ()=>{
      const chamber=getChartChamber("party-chart-chamber");
      if(partyCountsCache?.[chamber]) renderPartyChart(partyCountsCache[chamber]);
    });

    chamberSelect?.addEventListener("change",()=>{
      loadPartyChart();
    });
    chamberSelect?.addEventListener("mousedown",(event)=>event.stopPropagation());
    chamberSelect?.addEventListener("click",(event)=>event.stopPropagation());

    btn.addEventListener("click",(event)=>{
      event.preventDefault();
      openPartyChart();
    });
    closeBtn?.addEventListener("click",(event)=>{
      event.preventDefault();
      closePartyChart();
    });
    overlay.addEventListener("click",(event)=>{
      if(event.target===overlay) closePartyChart();
    });
    modal.addEventListener("click",(event)=>event.stopPropagation());

    function onPartyChartKeydown(event){
      if(overlay.classList.contains("hidden")) return;
      if(event.key==="Escape") closePartyChart();
    }
    document.addEventListener("keydown", onPartyChartKeydown);
    addCleanup(()=>document.removeEventListener("keydown", onPartyChartKeydown));

    const onResize=()=>{
      if(overlay.classList.contains("hidden")) return;
      const chamber=getChartChamber("party-chart-chamber");
      if(partyCountsCache?.[chamber]) renderPartyChart(partyCountsCache[chamber]);
    };
    window.addEventListener("resize", onResize);
    addCleanup(()=>window.removeEventListener("resize", onResize));
  }
  
  function termMatchesChamber(term, chamber){
    const value=(term?.chamber||"").toLowerCase();
    if(chamber==="senate"){
      return value.includes("senate")||value==="senator";
    }
    return value.includes("house")||value==="representative";
  }
  
  function getLatestTerm(terms){
    if(!Array.isArray(terms)||!terms.length) return null;
    return [...terms].sort((a,b)=>Number(b.congress||0)-Number(a.congress||0))[0];
  }
  
  function repRecordToCard(full){
    const allTerms=full.terms||full.allTerms||[];
    const congress=getCongress();
    const chamber=getChamber();
    const target=parseInt(congress,10);
    let term=allTerms.find(t=>Number(t.congress)===target&&termMatchesChamber(t, chamber));
    if(!term) term=getLatestTerm(allTerms);
    return {
      bioguideId:full.bioguideId||"",
      name:full.name||"Unknown",
      party:term?.party||"?",
      state:term?.state||"",
      district:term?.district||"",
      birth:full.birth||"",
      death:full.death||"",
      image:full.image||"",
      url:full.url||"",
      biography:full.biography||full.Bio||full.bio||"",
      networth:full.networth,
      allTerms,
    };
  }
  
  function formatSearchResultMeta(rep){
    const term=getLatestTerm(rep.terms||[]);
    const parts=[];
    if(rep.bioguideId) parts.push(rep.bioguideId);
    if(term?.state) parts.push(ABBR_TO_NAME[term.state]||term.state);
    const party=term?.party||"";
    if(party.startsWith("D")) parts.push("Democrat");
    else if(party.startsWith("R")) parts.push("Republican");
    else if(party) parts.push(party);
    if(rep.birth) parts.push(`b. ${String(rep.birth).slice(0,4)}`);
    return parts.join(" · ");
  }
  
  let repSearchRequestId=0;
  let repSearchResults=[];
  
  function hideRepSearchResults(){
    const input=el("rep-search-input");
    const list=el("rep-search-results");
    if(!list) return;
    list.classList.remove("visible");
    list.innerHTML="";
    repSearchResults=[];
    if(input) input.setAttribute("aria-expanded","false");
    scheduleNotifyParentHeight();
  }
  
  function renderRepSearchResults(reps, message){
    const list=el("rep-search-results");
    const input=el("rep-search-input");
    if(!list) return;
  
    if(message){
      list.innerHTML=`<li class="rep-search-empty">${message}</li>`;
      list.classList.add("visible");
      if(input) input.setAttribute("aria-expanded","true");
      scheduleNotifyParentHeight();
      return;
    }
  
    repSearchResults=reps;
    list.innerHTML=reps.map((rep,index)=>`
      <li
        class="rep-search-result"
        role="option"
        data-index="${index}"
        data-bioguide-id="${rep.bioguideId||""}"
      >
        <div class="rep-search-result-name">${rep.name||"Unknown"}</div>
        <div class="rep-search-result-meta">${formatSearchResultMeta(rep)}</div>
      </li>
    `).join("");
    list.classList.add("visible");
    if(input) input.setAttribute("aria-expanded","true");
    scheduleNotifyParentHeight();
  }
  
  async function fetchRepByBioguideId(bioguideId){
    const res=await fetch(`${REPS_API}/reps/${encodeURIComponent(bioguideId)}`);
    const data=await res.json().catch(()=>({}));
    if(!res.ok) return null;
    return data?.bioguideId ? data : null;
  }

  async function searchRepresentatives(query){
    const trimmed=query.trim();
    if(trimmed.length<2){
      hideRepSearchResults();
      return;
    }

    const requestId=++repSearchRequestId;
    renderRepSearchResults([], "Searching...");

    try{
      let reps=[];
      const bioguideQuery=/^[A-Za-z]\d+$/.test(trimmed) ? trimmed.toUpperCase() : null;

      if(bioguideQuery && bioguideQuery.length===7){
        const exactRep=await fetchRepByBioguideId(bioguideQuery);
        if(requestId!==repSearchRequestId) return;
        if(exactRep) reps=[exactRep];
      }

      if(!reps.length){
        const res=await fetch(
          `${REPS_API}/reps?name=${encodeURIComponent(trimmed)}&limit=12`
        );
        const data=await res.json().catch(()=>({}));
        if(requestId!==repSearchRequestId) return;
        if(!res.ok) throw new Error(data.error||"Search failed.");
        reps=(data.data||[]).filter(rep=>rep.bioguideId);
      }

      if(!reps.length){
        renderRepSearchResults([], "No representatives found.");
        return;
      }
      renderRepSearchResults(reps);
    }catch(error){
      if(requestId!==repSearchRequestId) return;
      renderRepSearchResults([], error.message||"Search failed.");
    }
  }
  
  async function openRepFromSearch(bioguideId){
    if(!bioguideId) return;
    hideRepSearchResults();
    const input=el("rep-search-input");
    if(input) input.value="";
  
    try{
      const res=await fetch(`${REPS_API}/reps/${encodeURIComponent(bioguideId)}`);
      const full=await res.json().catch(()=>({}));
      if(!res.ok) throw new Error(full.error||"Representative not found.");
      openRepCard(repRecordToCard(full));
    }catch(error){
      alert(error.message||"Could not open representative.");
    }
  }
  
  function initRepSearch(){
    const input=el("rep-search-input");
    const list=el("rep-search-results");
    const wrap=el("rep-search");
    if(!input||!list||!wrap) return;
  
    let debounceTimer=null;
  
    input.addEventListener("input",()=>{
      clearTimeout(debounceTimer);
      debounceTimer=setTimeout(()=>searchRepresentatives(input.value), 250);
    });
  
    input.addEventListener("keydown",(event)=>{
      if(event.key==="Escape"){
        hideRepSearchResults();
        input.blur();
        return;
      }
      if(event.key==="Enter"){
        event.preventDefault();
        const first=list.querySelector(".rep-search-result[data-bioguide-id]");
        if(first){
          openRepFromSearch(first.getAttribute("data-bioguide-id"));
        }
      }
    });
  
    list.addEventListener("click",(event)=>{
      const item=event.target.closest(".rep-search-result[data-bioguide-id]");
      if(!item) return;
      openRepFromSearch(item.getAttribute("data-bioguide-id"));
    });
  
    function onDocumentClickRepSearch(event){
      if(!wrap.contains(event.target)) hideRepSearchResults();
    }

    document.addEventListener("click", onDocumentClickRepSearch);
    addCleanup(() => document.removeEventListener("click", onDocumentClickRepSearch));
  }
  
  initHeaderCustomSelects();
  ensureMapModeControl();
  initRepSearch();
  initSharedBillsCard();
  initRepTable();
  initAgeChart();
  initGenderChart();
  initPartyChart();
  updateRepCommentAuthUi();

  if (window.ResizeObserver) {
    resizeObserver = new ResizeObserver(() => {
      syncRepListHeight();
    });
    resizeObserver.observe(root);
    const repSection = el('rep-section');
    const repComments = el('rep-comments');
    if (repSection) resizeObserver.observe(repSection);
    if (repComments) resizeObserver.observe(repComments);
  }

  window.addEventListener('resize', onWindowResize);
  addCleanup(() => window.removeEventListener('resize', onWindowResize));

  document.addEventListener('click', onDocumentClick);
  document.addEventListener('keydown', onDocumentKeydown);
  addCleanup(() => {
    document.removeEventListener('click', onDocumentClick);
    document.removeEventListener('keydown', onDocumentKeydown);
  });

  // Apply default avatars for comment images
  root.querySelectorAll('.rep-comment-avatar[data-default-avatar]').forEach((img) => {
    img.onerror = function () {
      this.onerror = null;
      this.src = REP_DEFAULT_AVATAR;
    };
  });

  function destroy() {
    if (resizeObserver) {
      resizeObserver.disconnect();
      resizeObserver = null;
    }
    cleanupFns.forEach((fn) => {
      try { fn(); } catch (e) { /* ignore */ }
    });
    d3.select('.dot-tooltip').remove();
  }

  function refreshAuth(){
    updateRepCommentAuthUi();
    if(repCommentsState.comments.length) renderRepComments();
  }

  return { destroy, refreshAuth };
}
