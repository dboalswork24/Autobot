const json = (value, status = 200) => new Response(JSON.stringify(value), {status,headers:{"content-type":"application/json; charset=utf-8"}});
function hexBytes(hex){if(!/^[0-9a-f]{64}$/i.test(hex))throw new Error("Invalid Discord public key");return Uint8Array.from(hex.match(/.{2}/g),x=>parseInt(x,16));}
async function verifyDiscord(request,raw,publicKey){const sig=request.headers.get("X-Signature-Ed25519"),ts=request.headers.get("X-Signature-Timestamp");if(!sig||!ts||!/^[0-9a-f]{128}$/i.test(sig)||Math.abs(Date.now()/1000-Number(ts))>300)return false;const key=await crypto.subtle.importKey("raw",hexBytes(publicKey),{name:"Ed25519"},false,["verify"]);return crypto.subtle.verify({name:"Ed25519"},key,Uint8Array.from(sig.match(/.{2}/g),x=>parseInt(x,16)),new TextEncoder().encode(ts+raw));}
function pick(html,patterns){for(const re of patterns){const m=html.match(re);if(m?.[1])return m[1].replace(/&amp;/g,"&").replace(/&quot;/g,'"').replace(/&#39;/g,"'").trim();}return "";}
function extract(html,destinationZip){
  const title=pick(html,[/<meta[^>]+property=["']og:title["'][^>]+content=["']([^"']+)/i,/<meta[^>]+name=["']twitter:title["'][^>]+content=["']([^"']+)/i,/<title[^>]*>([^<]+)/i]);
  let price="",inboundShipping=null;
  for(const m of html.matchAll(/<script[^>]*type=["']application\/ld\+json["'][^>]*>([\s\S]*?)<\/script>/gi)){
    try{
      const root=JSON.parse(m[1]),stack=Array.isArray(root)?[...root]:[root];
      while(stack.length){
        const x=stack.pop();if(!x||typeof x!=="object")continue;
        if(Array.isArray(x)){stack.push(...x);continue;}
        const types=Array.isArray(x["@type"])?x["@type"]:[x["@type"]];
        if(types.includes("Product")){
          const offers=Array.isArray(x.offers)?x.offers:[x.offers];
          for(const offer of offers){
            if(!offer)continue;
            const value=offer.price??offer.lowPrice;
            if(!price&&value!==undefined&&Number.isFinite(Number(value))&&Number(value)>0)price=String(Number(value));
            const detail=Array.isArray(offer.shippingDetails)?offer.shippingDetails[0]:offer.shippingDetails;
            const dest=detail?.shippingDestination?.address??detail?.shippingDestination;
            const postal=dest?.postalCode;
            const rate=detail?.shippingRate?.value??detail?.shippingRate?.price;
            if(postal&&String(postal)===String(destinationZip)&&rate!==undefined&&Number.isFinite(Number(rate))&&Number(rate)>=0)inboundShipping=Number(rate);
          }
        }
        stack.push(...Object.values(x));
      }
      if(price&&inboundShipping!==null)break;
    }catch{}
  }
  if(!price)price=pick(html,[/<meta[^>]+property=["']product:price:amount["'][^>]+content=["']([^"']+)/i,/<meta[^>]+itemprop=["']price["'][^>]+content=["']([^"']+)/i]);
  return{title:title.slice(0,180),price:/^\d+(\.\d{1,2})?$/.test(price)?price:"",inboundShipping};
}
function source(host){host=host.toLowerCase();if(host.includes("samsclub"))return"Sam's Club";if(host.includes("walmart"))return"Walmart";if(host.includes("costco"))return"Costco";if(host.includes("amazon"))return"Amazon";if(host.includes("facebook"))return"Facebook Marketplace";return"Other";}
async function productPage(link,destinationZip){const u=new URL(link);if(u.protocol!=="https:"||u.username||u.password)throw Error("Please provide a public HTTPS product link.");const r=await fetch(u,{headers:{"user-agent":"Mozilla/5.0 (compatible; AutobotProductResearch/1.0)","accept":"text/html"},redirect:"follow",signal:AbortSignal.timeout(9000)});if(!r.ok)throw Error("The product page could not be opened ("+r.status+").");const final=new URL(r.url);if(final.protocol!=="https:")throw Error("Unsupported redirect.");const data=extract((await r.text()).slice(0,1500000),destinationZip);return{...data,url:final.toString(),source:source(final.hostname)};}
async function dispatch(env,p,condition,price,destinationZip,givenShipping){const taxRate=Number(env.FL_PURCHASE_TAX_RATE||"0.07");const pageShipping=p.inboundShipping!==null&&p.inboundShipping!==undefined;const shippingKnown=givenShipping!==""||pageShipping;const shippingValue=givenShipping!==""?Number(givenShipping):(pageShipping?p.inboundShipping:0);const shippingStatus=givenShipping!==""?"CONFIRMED — user supplied checkout shipping to ZIP "+destinationZip:pageShipping?"PAGE METADATA quote for ZIP "+destinationZip+" — verify at checkout":"NOT AVAILABLE — no ZIP-specific checkout quote was published for ZIP "+destinationZip;const body={event_type:"product_research",client_payload:{source:p.source,title:p.title,url:p.url,condition,purchase_price:price,inbound_shipping:String(shippingValue),inbound_shipping_status:shippingStatus,destination_zip:destinationZip,purchase_tax:(Number(price)*taxRate).toFixed(2),purchase_tax_rate:String(taxRate),outbound_shipping:"7",packing_cost:"1",fee_rate:"0.136",fixed_fee:"0.40"}};const r=await fetch("https://api.github.com/repos/"+env.GITHUB_REPOSITORY+"/dispatches",{method:"POST",headers:{authorization:"Bearer "+env.GITHUB_TOKEN,accept:"application/vnd.github+json","content-type":"application/json","x-github-api-version":"2022-11-28","user-agent":"Autobot-Discord-Intake"},body:JSON.stringify(body)});if(!r.ok)throw Error("GitHub could not start research ("+r.status+"). Check token permissions.");}
async function edit(env,i,content){await fetch("https://discord.com/api/v10/webhooks/"+i.application_id+"/"+i.token+"/messages/@original",{method:"PATCH",headers:{"content-type":"application/json"},body:JSON.stringify({content})});}
export default{async fetch(req,env,ctx){if(req.method!=="POST")return new Response("Autobot Discord intake is online.");const raw=await req.text();try{if(!await verifyDiscord(req,raw,env.DISCORD_PUBLIC_KEY))return new Response("Invalid request signature",{status:401});const i=JSON.parse(raw);if(i.type===1)return json({type:1});if(i.type!==2||i.data?.name!=="research")return json({type:4,data:{content:"Unknown command.",flags:64}});const opts=Object.fromEntries((i.data.options||[]).map(o=>[o.name,o.value]));const link=String(opts.url||""),given=opts.price===undefined?"":String(opts.price),givenShipping=opts.shipping===undefined?"":String(opts.shipping);if(!link.startsWith("https://"))return json({type:4,data:{content:"Please provide an HTTPS product link.",flags:64}});if(given&&(!/^\d+(\.\d{1,2})?$/.test(given)||Number(given)<=0))return json({type:4,data:{content:"Price must be a positive amount, e.g. 98 or 98.50.",flags:64}});if(givenShipping&&(!/^\d+(\.\d{1,2})?$/.test(givenShipping)||Number(givenShipping)<0))return json({type:4,data:{content:"Shipping must be zero or a positive amount, e.g. 5.99.",flags:64}});const condition=opts.condition||"new";const destinationZip=String(env.DESTINATION_ZIP||"34946");const deferred=json({type:5,data:{flags:64}});ctx.waitUntil((async()=>{try{const p=await productPage(link,destinationZip);p.title=p.title||new URL(p.url).pathname.split("/").filter(Boolean).pop()?.replace(/[-_]/g," ")||"Product from link";const price=given||p.price;if(!price){await edit(env,i,"I found **"+p.title+"**, but couldn't reliably read its price. Run `/research` again and fill in only the price option.");return;}await dispatch(env,p,condition,price,destinationZip,givenShipping);const shippingNote=givenShipping!==""?" Using your supplied checkout shipping of $"+Number(givenShipping).toFixed(2)+" to ZIP "+destinationZip+".":p.inboundShipping===null?" Inbound shipping to ZIP "+destinationZip+" could not be read, so the final verdict will wait for that quote.":" Found a page-published shipping figure for ZIP "+destinationZip+"; verify it at checkout.";await edit(env,i,"Research started for **"+p.title+"** at **$"+Number(price).toFixed(2)+"** ("+condition+"). Florida purchase tax is estimated at 7%. "+shippingNote+" I'll post the completed report here. No purchase will be made.");}catch(e){await edit(env,i,"I couldn't start that research: "+String(e.message||e).slice(0,220));}})());return deferred;}catch{return json({error:"Request validation failed"},400);}}};

// temporary validation marker
