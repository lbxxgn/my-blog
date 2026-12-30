(function(){'use strict';let selectedTags=[];let selectedCategory=null;let selectedImages=[];let accessLevel='private';let draftKey='mobile_editor_draft';let isPublishing=false;let editorStatusTimer=null;let draftImagesOmitted=false;let draftRestorePromise=null;
const DRAFT_IMAGE_DB='mobile_editor_images';const DRAFT_IMAGE_STORE='images';let draftImageDbPromise=null;
const MAX_IMAGE_PREVIEW=9;let imagesExpanded=false; // 预览只显示 9 张，上传/发布不设张数上限，第 9 格显示 +N 展开
document.addEventListener('DOMContentLoaded',function(){initMobileEditor();draftRestorePromise=Promise.resolve(loadDraft()).catch(function(error){console.warn('Failed to load draft:',error);});updateAccessPill();updateAccessIcon();if(new URLSearchParams(window.location.search).get('openEditor')==='1'){openMobileEditor();}});
function openMobileEditor(){const overlay=document.getElementById('mobileEditorOverlay');const panel=document.getElementById('mobileEditorPanel');if(overlay&&panel){imagesExpanded=false;overlay.classList.add('show');panel.classList.add('show');document.body.style.overflow='hidden';setTimeout(()=>{const textarea=document.getElementById('mobileEditorTextarea');if(textarea)textarea.focus();},300);}}
window.openMobileEditor=openMobileEditor;function closeMobileEditor(){const overlay=document.getElementById('mobileEditorOverlay');const panel=document.getElementById('mobileEditorPanel');if(overlay&&panel){overlay.classList.remove('show');panel.classList.remove('show');document.body.style.overflow='';hideTagSuggest();}}
window.closeMobileEditor=closeMobileEditor;function hideTagSuggest(){const bar=document.getElementById('mobileEditorTagSuggest');if(bar)bar.style.display='none';activeHashToken=null;}function hasMeaningfulDraftContent(){const textarea=document.getElementById('mobileEditorTextarea');const title=document.getElementById('mobileEditorTitle');return Boolean((textarea&&textarea.value.trim().length>0)||(title&&title.value.trim().length>0)||selectedImages.length>0||selectedTags.length>0||selectedCategory);}
function dismissEditor(){if(isPublishing){showToast('正在发送，请稍候','error');setEditorStatus('正在发送，请稍候...','info',{persistent:true});return;}
if(hasMeaningfulDraftContent()){if(!saveDraft()){showToast('本机暂存失败，请检查浏览器存储空间','error');return;}setEditorStatus('');}else{clearDraft();}
closeMobileEditor();}
function setEditorStatus(message,type='info',options={}){const statusEl=document.getElementById('mobileEditorStatus');if(!statusEl)return;if(editorStatusTimer){clearTimeout(editorStatusTimer);editorStatusTimer=null;}
statusEl.textContent=message||'';statusEl.classList.remove('is-error','is-success','show');if(type==='error'){statusEl.classList.add('is-error');}else if(type==='success'){statusEl.classList.add('is-success');}
if(message){statusEl.classList.add('show');}
if(message&&!options.persistent){const duration=options.duration||2200;editorStatusTimer=setTimeout(()=>{statusEl.textContent='';statusEl.classList.remove('is-error','is-success','show');editorStatusTimer=null;},duration);}}
function showToast(message,type='success'){const toast=document.createElement('div');toast.className='toast-message';if(type==='error'){toast.classList.add('is-error');}
toast.textContent=message;document.body.appendChild(toast);setTimeout(()=>{toast.classList.add('show');},10);setTimeout(()=>{toast.classList.remove('show');setTimeout(()=>{toast.remove();},300);},2200);}
function setPublishButtonState(label,disabled=true){const publishBtn=document.getElementById('mobileEditorPublish');if(!publishBtn)return;publishBtn.disabled=disabled;publishBtn.textContent=label;}
function resetPublishButton(){const publishBtn=document.getElementById('mobileEditorPublish');if(!publishBtn)return;publishBtn.textContent=accessLevel==='private'?'🔒 记下（私密）':'记下';updatePublishButton();}
function saveAccessPref(){try{localStorage.removeItem('mobile_editor_access_pref');}catch(e){}}function restoreAccessPref(){try{localStorage.removeItem('mobile_editor_access_pref');}catch(e){}return 'private';}
function initMobileEditor(){try{if(navigator.storage&&typeof navigator.storage.persist==='function'){navigator.storage.persist().catch(function(){});}}catch(error){}
const closeBtn=document.getElementById('mobileEditorClose');if(closeBtn){closeBtn.addEventListener('click',dismissEditor);}
const overlay=document.getElementById('mobileEditorOverlay');if(overlay){overlay.addEventListener('click',function(e){if(e.target===overlay){dismissEditor();}});}
const textarea=document.getElementById('mobileEditorTextarea');if(textarea){textarea.addEventListener('input',function(){if(!isPublishing){setEditorStatus('');}
saveDraft();updatePublishButton();updateTagSuggest();});textarea.addEventListener('keyup',updateTagSuggest);textarea.addEventListener('click',updateTagSuggest);textarea.addEventListener('scroll',updateTagSuggest);}
const titleInput=document.getElementById('mobileEditorTitle');if(titleInput){titleInput.addEventListener('input',function(){if(!isPublishing){setEditorStatus('');}
saveDraft();});}
const publishBtn=document.getElementById('mobileEditorPublish');if(publishBtn){publishBtn.addEventListener('click',function(){publishPost(false);});}
const saveBtn=document.getElementById('mobileEditorSaveDraft');if(saveBtn){saveBtn.addEventListener('click',function(){if(isPublishing){showToast('正在发送，请稍候','error');return;}saveNoteDraft();});}
initToolbarButtons();initSelectors();}
function initToolbarButtons(){const imageBtn=document.getElementById('toolbarImage');if(imageBtn){imageBtn.addEventListener('click',function(){if(isPublishing){showToast('正在发送，请稍候','error');return;}const input=document.getElementById('mobileEditorImageInput');if(input)input.click();});}
const imageInput=document.getElementById('mobileEditorImageInput');if(imageInput){imageInput.addEventListener('change',handleImageSelect);}
const tagsBtn=document.getElementById('toolbarTags');if(tagsBtn){tagsBtn.addEventListener('click',openQuickTagInput);}
const categoryBtn=document.getElementById('toolbarCategory');if(categoryBtn){categoryBtn.addEventListener('click',openCategorySelector);}
const accessBtn=document.getElementById('toolbarAccess');if(accessBtn){accessBtn.addEventListener('click',toggleAccessLevel);}
document.querySelectorAll('#mobileEditorAccessSeg [data-access-mode]').forEach(function(b){b.addEventListener('click',function(){setAccessMode(b.getAttribute('data-access-mode'));});});const voiceBtn=document.getElementById('mobileEditorVoiceBtn');if(voiceBtn){voiceBtn.addEventListener('click',startOrStopVoiceInput);}
updateAccessPill();updateAccessIcon();}
function handleImageSelect(e){if(isPublishing){showToast('正在发送，请稍候','error');e.target.value='';return;}const files=e.target.files;if(!files||files.length===0)return;const invalid=Array.from(files).find(file=>!file.type.startsWith('image/')||file.size>50*1024*1024);if(invalid){showToast(invalid.type.startsWith('image/')?'图片过大（最大 50MB）':'不支持的文件类型','error');e.target.value='';return;}if(!isPublishing){setEditorStatus('');}
const filesToProcess=Array.from(files);e.target.value='';filesToProcess.forEach(file=>{queueImageUpload(file);});}
function createImageItem(file){return{id:newImageId(),file:file,previewUrl:URL.createObjectURL(file),url:null,name:file.name||'',persisted:false,uploadPromise:null,uploadError:null};}
function queueImageUpload(file){const item=createImageItem(file);
selectedImages.push(item);renderImages();updatePublishButton();
// 原始图片只进 IndexedDB，localStorage 里不写 base64
item.uploadPromise=prepareAndUploadImage(item);
return item.uploadPromise;}
async function prepareAndUploadImage(item){
const csrfToken=document.querySelector('meta[name="csrf_token"]')?.content;
item.persisted=await putDraftImage(item.id,item.file);
if(selectedImages.indexOf(item)<0){await deleteDraftImage(item.id);return;}
if(!item.persisted&&!isPublishing){setEditorStatus('图片暂存失败，发布时会重新上传','info');}
saveDraft();
try{await uploadImageItem(item,csrfToken);}catch(err){item.uploadError=err;}
if(selectedImages.indexOf(item)<0){releasePreview(item);return;}
if(item.url){if(!isPublishing){renderImages();releasePreview(item);setEditorStatus('图片已上传','success');}saveDraft();return;}
if(!isPublishing){showToast('图片上传失败：'+(item.uploadError&&item.uploadError.message||'未知错误'),'error');setEditorStatus('图片将随发布一起上传','info');}}
async function uploadImageItem(item,csrfToken){
const file=item.file||(item.dataUrl?await dataUrlToFile(item.dataUrl,'mobile-image.png'):null);
if(!file){throw new Error('图片无法读取，请重新选择');}
const fd=new FormData();fd.append('file',file);if(csrfToken){fd.append('csrf_token',csrfToken);}
const resp=await AppHttp.request('/admin/upload',{method:'POST',headers:csrfToken?{'X-CSRFToken':csrfToken}:{},body:fd,acceptErrors:true,silent:true});
const payload=await parseJsonResponse(resp);
const imageUrl=payload.url||payload.urls?.large||payload.urls?.original||payload.urls?.medium||payload.urls?.thumbnail;
if(!resp.ok||!payload.success||!imageUrl){throw new Error(payload.error||'上传失败');}
item.url=imageUrl;item.file=null;item.name='';item.persisted=false;item.uploadError=null;
await deleteDraftImage(item.id);
return item.url;}
function renderImages(){const container=document.getElementById('mobileEditorImages');if(!container)return;container.innerHTML='';
const collapsed=selectedImages.length>MAX_IMAGE_PREVIEW&&!imagesExpanded;
const visibleCount=collapsed?MAX_IMAGE_PREVIEW:selectedImages.length;
selectedImages.slice(0,visibleCount).forEach((img,index)=>{const item=document.createElement('div');item.className='mobile-editor-image-item';item.innerHTML=`<img src="${img.url||img.previewUrl||''}"alt=""><button type="button"class="mobile-editor-image-remove"data-index="${index}">×</button>`;
if(collapsed&&index===MAX_IMAGE_PREVIEW-1){const more=document.createElement('button');more.type='button';more.className='mobile-editor-image-more';more.textContent=`+${selectedImages.length-MAX_IMAGE_PREVIEW}`;more.setAttribute('aria-label',`还有 ${selectedImages.length-MAX_IMAGE_PREVIEW} 张图片，点击展开`);more.addEventListener('click',function(e){e.stopPropagation();imagesExpanded=true;renderImages();});item.appendChild(more);}
container.appendChild(item);});
const addBtn=document.createElement('button');addBtn.type='button';addBtn.className='mobile-editor-image-item mobile-editor-add-image';addBtn.innerHTML='+';addBtn.addEventListener('click',function(){if(isPublishing){return;}document.getElementById('mobileEditorImageInput').click();});container.appendChild(addBtn);
if(imagesExpanded&&selectedImages.length>MAX_IMAGE_PREVIEW){const collapseBtn=document.createElement('button');collapseBtn.type='button';collapseBtn.className='mobile-editor-image-item mobile-editor-collapse-images';collapseBtn.textContent='收起';collapseBtn.addEventListener('click',function(){imagesExpanded=false;renderImages();});container.appendChild(collapseBtn);}
container.querySelectorAll('.mobile-editor-image-remove').forEach(btn=>{btn.addEventListener('click',function(e){e.stopPropagation();if(isPublishing){showToast('正在发送，请稍候','error');return;}const index=parseInt(this.getAttribute('data-index'));const removed=selectedImages[index];if(removed){releasePreview(removed);deleteDraftImage(removed.id);}selectedImages.splice(index,1);renderImages();saveDraft();updatePublishButton();});});}
function initSelectors(){document.querySelectorAll('.selector-close, .selector-overlay').forEach(el=>{el.addEventListener('click',function(e){if(e.target===el||el.classList.contains('selector-close')){closeSelectors();}});});const tagsInput=document.getElementById('tagsQuickInput');if(tagsInput){tagsInput.addEventListener('input',function(){renderTagsList(this.value);});tagsInput.addEventListener('keydown',function(e){if(e.key==='Enter'){e.preventDefault();submitQuickTagInput();}});}}
function openTagsSelector(){if(isPublishing){showToast('正在发送，请稍候','error');return;}const overlay=document.getElementById('tagsSelectorOverlay');const panel=document.getElementById('tagsSelectorPanel');const input=document.getElementById('tagsQuickInput');if(overlay&&panel){overlay.classList.add('show');panel.classList.add('show');if(input){input.value='';}
renderTagsList('');setTimeout(()=>{if(input){input.focus();}},80);}}
function openQuickTagInput(){openTagsSelector();}
function resolveTagByName(name,index){const allTags=window.availableTags||[];const matchedTag=allTags.find(tag=>String(tag.name||'').toLowerCase()===name.toLowerCase());if(matchedTag){return matchedTag;}
const newTag={id:Date.now()+index,name};allTags.push(newTag);window.availableTags=allTags;return newTag;}
function parseTagNames(rawValue){return Array.from(new Set(String(rawValue||'').split(/[#,\s，]+/).map(name=>name.trim()).filter(Boolean).slice(0,10)));}
function mergeTagNames(tagNames){tagNames.forEach((name,index)=>{const exists=selectedTags.some(tag=>String(tag.name||'').toLowerCase()===name.toLowerCase());if(!exists){selectedTags.push(resolveTagByName(name,index));}});renderSelections();saveDraft();}
function submitQuickTagInput(){const input=document.getElementById('tagsQuickInput');if(!input){return;}
const names=parseTagNames(input.value);if(names.length===0){return;}
mergeTagNames(names);input.value='';renderTagsList('');input.focus();}
function renderTagsList(query=''){const container=document.getElementById('tagsSelectorContent');if(!container)return;const allTags=window.availableTags||[];const normalizedQuery=String(query||'').trim().toLowerCase();const selectedTagIds=new Set(selectedTags.map(tag=>tag.id));const suggestedTags=allTags.filter(tag=>!selectedTagIds.has(tag.id)).filter(tag=>!normalizedQuery||String(tag.name||'').toLowerCase().includes(normalizedQuery)).slice(0,12);let html='<div class="selector-helper">回车可直接添加，点标签也能快速选中。</div>';if(normalizedQuery){const exactMatch=allTags.some(tag=>String(tag.name||'').toLowerCase()===normalizedQuery);if(!exactMatch){html+=`<div class="selector-section-title">快速添加</div><div class="selector-chip-grid"><button type="button"class="selector-chip create"data-create-tag="${escapeHtmlAttr(query)}">+创建#${escapeHtml(query.trim())}</button></div>`;}}
if(selectedTags.length>0){html+='<div class="selector-section-title">已选标签</div><div class="selector-chip-grid">';selectedTags.forEach(tag=>{html+=renderTagChip(tag,true);});html+='</div>';}
html+='<div class="selector-section-title">推荐标签</div>';if(suggestedTags.length>0){html+='<div class="selector-chip-grid">';suggestedTags.forEach(tag=>{html+=renderTagChip(tag,false);});html+='</div>';}else{html+='<div class="selector-empty">没有匹配的推荐标签，直接回车就能创建。</div>';}
container.innerHTML=html;container.querySelectorAll('[data-tag-id]').forEach(item=>{item.addEventListener('click',function(){const tagId=Number(this.getAttribute('data-tag-id'));if(tagId){toggleTagSelection(tagId);}});});container.querySelectorAll('[data-create-tag]').forEach(item=>{item.addEventListener('click',function(){const name=this.getAttribute('data-create-tag');if(!name){return;}
mergeTagNames(parseTagNames(name));const input=document.getElementById('tagsQuickInput');if(input){input.value='';input.focus();}
renderTagsList('');});});}
function renderTagChip(tag,isSelected){return`<button type="button"class="selector-chip ${isSelected ? 'active' : ''}"data-tag-id="${tag.id}">#${escapeHtml(tag.name)}</button>`;}
function toggleTagSelection(tagId){const tag=(window.availableTags||[]).find(t=>t.id===tagId);if(!tag)return;const index=selectedTags.findIndex(t=>t.id===tagId);if(index>-1){selectedTags.splice(index,1);}else{selectedTags.push(tag);}
const currentQuery=document.getElementById('tagsQuickInput')?.value||'';renderTagsList(currentQuery);renderSelections();saveDraft();}
function openCategorySelector(){if(isPublishing){showToast('正在发送，请稍候','error');return;}const overlay=document.getElementById('categorySelectorOverlay');const panel=document.getElementById('categorySelectorPanel');if(overlay&&panel){overlay.classList.add('show');panel.classList.add('show');renderCategoryList();}}
function renderCategoryList(){const container=document.getElementById('categorySelectorContent');if(!container)return;const allCategories=window.availableCategories||[];let html='';html+=`<div class="selector-item ${!selectedCategory ? 'selected' : ''}"data-category-id=""><span class="selector-item-name">无分类</span><span class="selector-item-check">${!selectedCategory?'✓':''}</span></div>`;allCategories.forEach(cat=>{const isSelected=selectedCategory&&selectedCategory.id===cat.id;html+=`<div class="selector-item ${isSelected ? 'selected' : ''}"data-category-id="${cat.id}"><span class="selector-item-name">${cat.name}</span><span class="selector-item-check">${isSelected?'✓':''}</span></div>`;});container.innerHTML=html;container.querySelectorAll('.selector-item').forEach(item=>{item.addEventListener('click',function(){const catId=this.getAttribute('data-category-id');if(catId===''){selectedCategory=null;}else{selectedCategory=(window.availableCategories||[]).find(c=>c.id===parseInt(catId));}
renderCategoryList();renderSelections();closeSelectors();saveDraft();});});}
function renderSelections(){const container=document.getElementById('mobileEditorSelections');if(!container)return;let html='';if(selectedCategory){html+=`<span class="selection-pill">📂 ${selectedCategory.name}</span>`;}
selectedTags.forEach(tag=>{html+=`<span class="selection-pill remove">#${tag.name}<span class="selection-pill-remove"data-tag-id="${tag.id}">×</span></span>`;});container.innerHTML=html;container.style.display=(selectedCategory||selectedTags.length>0)?'flex':'none';container.querySelectorAll('.selection-pill-remove').forEach(btn=>{btn.addEventListener('click',function(e){e.stopPropagation();const tagId=parseInt(this.getAttribute('data-tag-id'));selectedTags=selectedTags.filter(t=>t.id!==tagId);renderSelections();saveDraft();});});}
function closeSelectors(){document.querySelectorAll('.selector-overlay, .selector-panel').forEach(el=>{el.classList.remove('show');});}
function toggleAccessLevel(){if(isPublishing){showToast('正在发送，请稍候','error');return;}const levels=['public','login','private'];const currentIndex=levels.indexOf(accessLevel);accessLevel=levels[(currentIndex+1)%levels.length];saveAccessPref();updateAccessPill();updateAccessIcon();saveDraft();}
function updateAccessPill(){document.querySelectorAll('#mobileEditorAccessSeg [data-access-mode]').forEach(function(b){const on=b.getAttribute('data-access-mode')===accessLevel;b.classList.toggle('active',on);b.setAttribute('aria-pressed',on?'true':'false');});const pb=document.getElementById('mobileEditorPublish');if(pb&&!isPublishing)pb.textContent=accessLevel==='private'?'🔒 记下（私密）':'记下';const tt=document.getElementById('mobileEditorTitleText');if(tt)tt.textContent='日常随记';const ta=document.getElementById('mobileEditorTextarea');if(ta)ta.placeholder=accessLevel==='private'?'随便写点什么，只有你自己能看到…':'公开随记：其他人也能在首页看到…';}
function setAccessMode(mode){if(isPublishing){showToast('正在发送，请稍候','error');return;}if(['public','login','private'].indexOf(mode)===-1)return;accessLevel=mode;saveAccessPref();updateAccessPill();updateAccessIcon();saveDraft();}
function updateAccessIcon(){const icon=document.getElementById('toolbarAccessIcon');if(!icon)return;const icons={public:`<svg viewBox="0 0 24 24"fill="none"><circle cx="12"cy="12"r="8"></circle><path d="M4 12h16"></path><path d="M12 4c2.4 2.3 3.6 5 3.6 8s-1.2 5.7-3.6 8"></path><path d="M12 4c-2.4 2.3-3.6 5-3.6 8s1.2 5.7 3.6 8"></path></svg>`,login:`<svg viewBox="0 0 24 24"fill="none"><path d="M12 3.5a6.5 6.5 0 0 0-6.5 6.5v3.2"></path><path d="M18.5 13.2V10A6.5 6.5 0 0 0 12 3.5"></path><rect x="4.5"y="12.5"width="15"height="8"rx="2.5"></rect></svg>`,private:`<svg viewBox="0 0 24 24"fill="none"><path d="M12 4.5a4.5 4.5 0 0 0-4.5 4.5v3"></path><path d="M16.5 12V9A4.5 4.5 0 0 0 12 4.5"></path><rect x="5.5"y="12"width="13"height="8.5"rx="2.5"></rect><path d="M12 15.2v2.1"></path></svg>`};icon.innerHTML=icons[accessLevel]||icons.public;}
window.createNewTag=function(){if(isPublishing){showToast('正在发送，请稍候','error');return;}openTagsSelector();const input=document.getElementById('tagsQuickInput');if(input){input.focus();showToast('直接输入标签后回车即可创建');}};function updatePublishButton(){const textarea=document.getElementById('mobileEditorTextarea');const publishBtn=document.getElementById('mobileEditorPublish');if(textarea&&publishBtn){const hasContent=textarea.value.trim().length>0||selectedImages.length>0;publishBtn.disabled=isPublishing||!hasContent;}}
function newImageId(){try{if(window.crypto&&typeof crypto.randomUUID==='function'){return crypto.randomUUID();}}catch(e){}return'img-'+Date.now()+'-'+Math.random().toString(36).slice(2,10);}
function openDraftImageDb(){if(draftImageDbPromise){return draftImageDbPromise;}
draftImageDbPromise=new Promise(function(resolve){if(!window.indexedDB){resolve(null);return;}
let request;try{request=indexedDB.open(DRAFT_IMAGE_DB,1);}catch(error){resolve(null);return;}
request.onupgradeneeded=function(){const db=request.result;if(db&&!db.objectStoreNames.contains(DRAFT_IMAGE_STORE)){db.createObjectStore(DRAFT_IMAGE_STORE);}};
request.onsuccess=function(){resolve(request.result||null);};
request.onerror=function(){resolve(null);};
request.onblocked=function(){resolve(null);};});
return draftImageDbPromise;}
async function withDraftImageStore(mode,handler){const db=await openDraftImageDb();if(!db){return null;}
return new Promise(function(resolve){try{const tx=db.transaction(DRAFT_IMAGE_STORE,mode);handler(tx.objectStore(DRAFT_IMAGE_STORE));tx.oncomplete=function(){resolve(true);};tx.onerror=function(){resolve(null);};tx.onabort=function(){resolve(null);};}catch(error){resolve(null);}});}
async function putDraftImage(id,blob){if(!id||!blob){return false;}return(await withDraftImageStore('readwrite',function(store){store.put({blob:blob,savedAt:Date.now()},id);}))===true;}
async function deleteDraftImage(id){if(!id){return false;}return(await withDraftImageStore('readwrite',function(store){store.delete(id);}))===true;}
async function clearDraftImages(){await withDraftImageStore('readwrite',function(store){store.clear();});}
async function getDraftImage(id){if(!id){return null;}const db=await openDraftImageDb();if(!db){return null;}
return new Promise(function(resolve){try{const tx=db.transaction(DRAFT_IMAGE_STORE,'readonly');const request=tx.objectStore(DRAFT_IMAGE_STORE).get(id);request.onsuccess=function(){const value=request.result;if(!value){resolve(null);return;}resolve(value instanceof Blob?value:(value.blob||null));};request.onerror=function(){resolve(null);};}catch(error){resolve(null);}});}
async function pruneDraftImages(keepIds){const keep=new Set((keepIds||[]).filter(Boolean));const db=await openDraftImageDb();if(!db){return;}
// 只清理「没被引用且写入超过 10 分钟」的 blob，避免误删刚选入、还没来得及写草稿的图片
const cutoff=Date.now()-10*60*1000;
await new Promise(function(resolve){try{const tx=db.transaction(DRAFT_IMAGE_STORE,'readwrite');const store=tx.objectStore(DRAFT_IMAGE_STORE);const request=store.openCursor();request.onsuccess=function(){const cursor=request.result;if(!cursor){resolve();return;}
const value=cursor.value;const savedAt=value instanceof Blob?0:(Number(value&&value.savedAt)||0);
if(!keep.has(cursor.key)&&savedAt<cutoff){try{cursor.delete();}catch(error){}}
cursor.continue();};request.onerror=function(){resolve();};tx.oncomplete=function(){resolve();};tx.onabort=function(){resolve();};}catch(error){resolve();}});}
function releasePreview(item){if(item&&item.previewUrl&&item.previewUrl.indexOf('blob:')===0){try{URL.revokeObjectURL(item.previewUrl);}catch(error){}item.previewUrl=null;}}
function buildDraftImages(){return selectedImages.reduce(function(list,image){if(!image){return list;}
if(image.url){list.push({url:image.url});}
else if(!draftImagesOmitted&&image.persisted&&image.id){list.push({id:image.id,name:image.name||''});}
return list;},[]);}
function saveDraft(){const title=document.getElementById('mobileEditorTitle')?.value||'';const content=document.getElementById('mobileEditorTextarea')?.value||'';const draft={title,content,tags:selectedTags,category:selectedCategory,images:buildDraftImages(),accessLevel,savedAt:Date.now()};
try{localStorage.setItem(draftKey,JSON.stringify(draft));return true;}catch(e){console.warn('Failed to save draft:',e);
if(!draftImagesOmitted){draftImagesOmitted=true;try{localStorage.setItem(draftKey,JSON.stringify(Object.assign({},draft,{images:[]})));showToast('本地存储空间不足，已保存文字草稿，图片未保存','error');return true;}catch(inner){console.warn('Failed to save text-only draft:',inner);}}
showToast('本地草稿保存失败，可能是存储空间不足','error');return false;}}
async function blobFromDataUrl(dataUrl){try{const response=await fetch(dataUrl);return await response.blob();}catch(error){return null;}}
async function restoreDraftImages(entries){const restored=[];const keepIds=[];let missing=0;
for(let index=0;index<entries.length;index++){const entry=entries[index];if(!entry){continue;}
if(typeof entry==='string'){
if(entry.indexOf('data:')===0){const blob=await blobFromDataUrl(entry);if(blob){const id=newImageId();const persisted=await putDraftImage(id,blob);restored.push({id:id,file:blob,previewUrl:URL.createObjectURL(blob),url:null,name:'',persisted:persisted});if(persisted){keepIds.push(id);}}else{restored.push({id:null,file:null,previewUrl:entry,url:null,dataUrl:entry,name:'',persisted:false});}continue;}
restored.push({id:null,file:null,previewUrl:null,url:entry,name:'',persisted:false});continue;}
if(entry.url){restored.push({id:null,file:null,previewUrl:null,url:entry.url,name:entry.name||'',persisted:false});continue;}
if(entry.id){const blob=await getDraftImage(entry.id);if(blob){restored.push({id:entry.id,file:blob,previewUrl:URL.createObjectURL(blob),url:null,name:entry.name||'',persisted:true});keepIds.push(entry.id);}else{missing++;}}
}
const existing=selectedImages.slice();
existing.forEach(function(image){if(image&&image.persisted&&image.id){keepIds.push(image.id);}});
selectedImages=restored.concat(existing);renderImages();
if(missing>0){setEditorStatus(`有 ${missing} 张未上传的图片本地已失效，请重新选择`,'error',{duration:4000});}
return keepIds;}
async function loadDraft(){let draftData=null;try{draftData=localStorage.getItem(draftKey);}catch(e){return;}
accessLevel=restoreAccessPref();updateAccessPill();updatePublishButton();
if(!draftData){await pruneDraftImages([]);return;}
let draft=null;try{draft=JSON.parse(draftData);}catch(e){console.warn('Failed to parse draft:',e);await pruneDraftImages([]);return;}
const hasDraftState=draft&&(String(draft.title||'').trim().length>0||String(draft.content||'').trim().length>0||(Array.isArray(draft.images)&&draft.images.length>0)||(Array.isArray(draft.tags)&&draft.tags.length>0)||draft.category);
if(!hasDraftState){await pruneDraftImages([]);return;}
if(Date.now()-draft.savedAt>24*60*60*1000){clearDraft();return;}
if(document.getElementById('mobileEditorTitle')){document.getElementById('mobileEditorTitle').value=draft.title||'';}
if(document.getElementById('mobileEditorTextarea')){document.getElementById('mobileEditorTextarea').value=draft.content||'';}
selectedTags=draft.tags||[];selectedCategory=draft.category||null;accessLevel=draft.accessLevel||restoreAccessPref();
renderSelections();updateAccessPill();updatePublishButton();
let keepIds=[];
if(Array.isArray(draft.images)&&draft.images.length>0){keepIds=await restoreDraftImages(draft.images);}
await pruneDraftImages(keepIds);
updatePublishButton();}
function clearDraft(){try{localStorage.removeItem(draftKey);}catch(e){}
draftImagesOmitted=false;selectedImages.forEach(releasePreview);clearDraftImages();imagesExpanded=false;
selectedTags=[];selectedCategory=null;selectedImages=[];accessLevel=restoreAccessPref();const titleInput=document.getElementById('mobileEditorTitle');const textarea=document.getElementById('mobileEditorTextarea');if(titleInput)titleInput.value='';if(textarea)textarea.value='';renderSelections();renderImages();updateAccessPill();updatePublishButton();}
async function publishPost(isDraft=false){
    if (!isDraft && accessLevel!=='private' && !window.confirm('确认公开这条日常随记？公开后其他人能在首页看到（不会进入相邻文章导航）。')) return;
    // Double-lock: memory flag + DOM disabled check
    const publishBtn = document.getElementById('mobileEditorPublish');
    if (isPublishing || (publishBtn && publishBtn.disabled)) {
        return;
    }
    // 先占锁，避免等待草稿恢复期间被第二次点击穿透
    isPublishing = true;
    if (publishBtn) publishBtn.disabled = true;

    // 草稿图片还在从 IndexedDB 恢复时先等它完成，避免发布时漏图
    if (draftRestorePromise) {
        setEditorStatus('正在恢复草稿图片...', 'info', {persistent: true});
        try {
            await Promise.race([draftRestorePromise, new Promise(function (resolve) { setTimeout(resolve, 5000); })]);
        } catch (error) {}
    }

    const title = document.getElementById('mobileEditorTitle')?.value || '';
    const content = document.getElementById('mobileEditorTextarea')?.value || '';
    if (!content.trim() && selectedImages.length === 0) {
        isPublishing = false;
        resetPublishButton();
        setEditorStatus('至少输入一点内容，或带上一张图片。', 'error');
        showToast('请输入内容或添加图片', 'error');
        return;
    }

    setPublishButtonState(isDraft ? '正在保存草稿...' : '正在记下...');
        setEditorStatus(isDraft ? '正在保存草稿...' : '正在记下...', 'info', {persistent: true});

    let success = false;
    try {
        const csrfToken = document.querySelector('meta[name="csrf_token"]')?.content;
        const uploadedImageUrls = await uploadSelectedImages(csrfToken);
        const composedContent = composePostContent(content, uploadedImageUrls);
        setEditorStatus('正在发送内容...', 'info', {persistent: true});

        const formData = new FormData();
        formData.append('title', title || buildTitleFromContent(composedContent, uploadedImageUrls.length));
        formData.append('content', composedContent);
        formData.append('is_published', isDraft ? '0' : 'true');
        formData.append('local_date', formatMobilePostDate());
        formData.append('access_level', accessLevel);
        formData.append('type', 'note');
        formData.append('kind', 'moment');
        if (csrfToken) { formData.append('csrf_token', csrfToken); }
        if (selectedCategory) { formData.append('category_id', selectedCategory.id); }
        if (selectedTags.length > 0) { formData.append('tags', selectedTags.map(t => t.name).join(', ')); }

        const response = await AppHttp.request('/admin/new', {
            method: 'POST',
            headers: {'X-CSRFToken': csrfToken, 'X-Requested-With': 'XMLHttpRequest'},
            body: formData,
            acceptErrors: true,
            silent: true
        });

        const payload = await parseJsonResponse(response);
        if (response.ok && payload.success) {
            success = true;
            const wasPrivate = accessLevel === 'private';
            clearDraft();
            closeMobileEditor();
            setEditorStatus('');
            showToast(isDraft ? '草稿已保存到「日常随记 → 草稿箱」' : (wasPrivate ? '已记下私密随记' : '已记下公开随记'));
            try {
                window.dispatchEvent(new CustomEvent('quicknote:saved', { detail: { post_id: payload.post_id, private: wasPrivate, draft: isDraft } }));
                window.dispatchEvent(new CustomEvent('quicknote:draft-saved', { detail: { post_id: payload.post_id, draft: isDraft } }));
            } catch (err) {}
            if (isDraft) {
                return;
            }
            if (wasPrivate) {
                if (window.location.pathname === '/') {
                    const refreshedPriv = window.InfiniteScroll && typeof window.InfiniteScroll.refresh === 'function'
                        ? await window.InfiniteScroll.refresh()
                        : false;
                    if (refreshedPriv) { window.scrollTo({ top: 0, behavior: 'smooth' }); return; }
                    window.location.reload();
                    return;
                }
                return;
            }
            if (payload.redirect) {
                setTimeout(() => { window.location.href = payload.redirect; }, 500);
                return;
            }
            const refreshed = window.InfiniteScroll && typeof window.InfiniteScroll.refresh === 'function'
                ? await window.InfiniteScroll.refresh()
                : false;
            if (refreshed) {
                window.scrollTo({top: 0, behavior: 'smooth'});
                return;
            }
            setTimeout(() => { window.location.href = '/'; }, 500);
        } else {
            // 校验失败/登录过期等：后端返回 JSON 错误，草稿保留
            throw new Error(payload.message || payload.error || '发布失败，请稍后重试');
        }
    } catch (error) {
        console.error('Publish error:', error);
        setEditorStatus(error.message || '发布失败，请稍后重试。', 'error', {persistent: true});
        showToast(`发布失败：${error.message || '未知错误'}`, 'error');
    } finally {
        isPublishing = false;
        resetPublishButton();
    }
}
async function uploadSelectedImages(csrfToken){if(selectedImages.length===0){return[];}
const uploadedUrls=[];for(let index=0;index<selectedImages.length;index++){const image=selectedImages[index];if(image.url){uploadedUrls.push(image.url);continue;}
if(image.uploadPromise){setPublishButtonState(`上传中 ${index+1}/${selectedImages.length}`);setEditorStatus(`正在等待第 ${index+1}张图片上传完成，共 ${selectedImages.length}张`,'info',{persistent:true});let uploadTimer=null;try{await Promise.race([image.uploadPromise,new Promise(function(resolve,reject){uploadTimer=setTimeout(function(){reject(new Error('upload-timeout'));},60000);})]);}catch(error){if(!image.url){throw new Error(`第 ${index+1}张图片上传未完成，请稍后重试`);}}finally{if(uploadTimer){clearTimeout(uploadTimer);}}}
if(image.url){uploadedUrls.push(image.url);continue;}
setPublishButtonState(`上传中 ${index+1}/${selectedImages.length}`);setEditorStatus(`正在上传第 ${index+1}张图片，共 ${selectedImages.length}张`,'info',{persistent:true});
let imageUrl;try{imageUrl=await uploadImageItem(image,csrfToken);}catch(error){throw new Error((error&&error.message)||`第 ${index+1}张图片上传失败`);}
if(!imageUrl){throw new Error(`第 ${index+1}张图片上传后没有返回可用地址`);}
uploadedUrls.push(imageUrl);}
setPublishButtonState('发送中...');return uploadedUrls;}
function preserveLeadingSpaces(text){// 将每行行首的空格/制表符转换为 &nbsp;，防止发布时被 trim 或 Markdown 吞掉
return String(text||'').replace(/^[ \t]+/gm,function(match){const expanded=match.replace(/\t/g,'    ');return '&nbsp;'.repeat(expanded.length);});}
function composePostContent(content,imageUrls){// 纯文本须转为 HTML：转义特殊字符、保留行首缩进，并按段落包成 <p>，否则浏览器会把换行折叠成空格
const text=String(content||'').replace(/\s+$/,'');
const parts=[];
if(text){const escaped=escapeHtml(text);
preserveLeadingSpaces(escaped).split(/\r?\n/).forEach(line=>{parts.push(`<p>${line||'<br>'}</p>`);});}
(imageUrls||[]).forEach(url=>{parts.push(`<p><img src="${escapeHtmlAttr(url)}" alt=""></p>`);});
return parts.join('')||'<p><br></p>';}
async function dataUrlToFile(dataUrl,fallbackName){if(!dataUrl||typeof dataUrl!=='string'||!dataUrl.startsWith('data:')){return null;}
const response=await fetch(dataUrl);const blob=await response.blob();const mimeType=blob.type||'image/png';const extension=mimeType.split('/')[1]||'png';return new File([blob],fallbackName.replace(/\.\w+$/,`.${extension}`),{type:mimeType});}
async function parseJsonResponse(response){const responseClone=response.clone();try{return await response.json();}catch(error){const text=await responseClone.text();return{success:false,error:text||'服务器返回了无法解析的响应'};}}
let activeHashToken=null;function getCaretCoordinates(textarea,caretIndex){const mirror=document.createElement('div');const style=window.getComputedStyle(textarea);['boxSizing','width','paddingTop','paddingRight','paddingBottom','paddingLeft','borderTopWidth','borderRightWidth','borderBottomWidth','borderLeftWidth','fontFamily','fontSize','fontWeight','lineHeight','letterSpacing','textIndent','whiteSpace','wordBreak','overflowWrap','tabSize'].forEach(prop=>{mirror.style[prop]=style[prop];});mirror.style.position='absolute';mirror.style.visibility='hidden';mirror.style.whiteSpace='pre-wrap';mirror.style.wordWrap='break-word';mirror.style.top='0';mirror.style.left='-9999px';mirror.textContent=textarea.value.slice(0,caretIndex);const marker=document.createElement('span');marker.textContent='​';mirror.appendChild(marker);document.body.appendChild(mirror);const lineHeight=parseFloat(style.lineHeight)||parseFloat(style.fontSize)*1.5||24;const coords={top:marker.offsetTop,left:marker.offsetLeft,height:lineHeight};document.body.removeChild(mirror);return coords;}
function positionTagSuggest(textarea,bar,caret){const coords=getCaretCoordinates(textarea,caret);const taRect=textarea.getBoundingClientRect();const panel=document.getElementById('mobileEditorPanel');const panelRect=panel?panel.getBoundingClientRect():{top:0,left:0};let top=taRect.top-panelRect.top+coords.top-textarea.scrollTop+coords.height+6;let left=taRect.left-panelRect.left+coords.left-4;left=Math.max(12,Math.min(left,window.innerWidth-160));bar.style.top=top+'px';bar.style.left=left+'px';const barRect=bar.getBoundingClientRect();if(barRect.bottom>window.innerHeight-8){const flipped=taRect.top-panelRect.top+coords.top-textarea.scrollTop-bar.offsetHeight-6;if(flipped>0){bar.style.top=flipped+'px';bar.style.bottom='auto';}}}
function updateTagSuggest(){const textarea=document.getElementById('mobileEditorTextarea');const bar=document.getElementById('mobileEditorTagSuggest');if(!textarea||!bar)return;const caret=textarea.selectionStart||0;const before=textarea.value.slice(0,caret);const match=before.match(/(?:^|[\s，。,.!！？?；;：:])#([^\s#]{0,20})$/);if(!match){activeHashToken=null;bar.style.display='none';return;}
activeHashToken={start:caret-match[1].length-1,end:caret};renderTagSuggest(match[1]);if(bar.style.display!=='none'){positionTagSuggest(textarea,bar,caret);}}
function renderTagSuggest(query){const bar=document.getElementById('mobileEditorTagSuggest');if(!bar)return;const normalized=String(query||'').trim().toLowerCase();const selectedIds=new Set(selectedTags.map(t=>t.id));const suggestions=(window.availableTags||[]).filter(t=>!selectedIds.has(t.id)).filter(t=>!normalized||String(t.name||'').toLowerCase().includes(normalized)).slice(0,10);const exactMatch=(window.availableTags||[]).some(t=>String(t.name||'').toLowerCase()===normalized);if(!normalized&&suggestions.length===0){bar.style.display='none';return;}
let html='<span class="tag-suggest-hint">选择标签</span>';suggestions.forEach(tag=>{html+=`<button type="button"class="selector-chip"data-suggest-tag="${escapeHtmlAttr(tag.name)}">#${escapeHtml(tag.name)}</button>`;});if(normalized&&!exactMatch){html+=`<button type="button"class="selector-chip create"data-suggest-tag="${escapeHtmlAttr(query.trim())}">+创建#${escapeHtml(query.trim())}</button>`;}
bar.innerHTML=html;bar.style.display='flex';bar.querySelectorAll('[data-suggest-tag]').forEach(btn=>{btn.addEventListener('click',function(){applySuggestedTag(this.getAttribute('data-suggest-tag'));});});}
function applySuggestedTag(name){const textarea=document.getElementById('mobileEditorTextarea');const bar=document.getElementById('mobileEditorTagSuggest');if(!name)return;mergeTagNames(parseTagNames(name));if(textarea&&activeHashToken){textarea.value=textarea.value.slice(0,activeHashToken.start)+textarea.value.slice(activeHashToken.end);textarea.selectionStart=textarea.selectionEnd=activeHashToken.start;textarea.focus();}
activeHashToken=null;if(bar)bar.style.display='none';saveDraft();updatePublishButton();showToast(`已添加标签 #${name}`);}
async function saveNoteDraft(){if(!document.getElementById('mobileEditorTextarea')?.value.trim()&&selectedImages.length===0){showToast('至少输入一点内容或添加图片再存草稿','error');return;}await publishPost(true);}
function buildTitleFromContent(content,imageCount=0){const normalized=String(content||'').replace(/<img[^>]*>/gi,' ').replace(/<[^>]+>/g,' ').replace(/&nbsp;/gi,' ').replace(/&quot;/g,'"').replace(/&#39;/g,"'").replace(/&lt;/g,'<').replace(/&gt;/g,'>').replace(/&amp;/g,'&').replace(/\s+/g,' ').trim();const fallbackDate=formatMobilePostDate();if(!normalized){return imageCount>0?`图片随记 · ${fallbackDate}`:`移动随记 · ${fallbackDate}`;}
const titleCandidate=normalized.replace(/[。！？!?.，,、；;：:]+$/,'').slice(0,24).trim();if(titleCandidate.length>=6){return titleCandidate;}
return`${titleCandidate||'移动随记'}· ${fallbackDate}`;}
function formatMobilePostDate(){const now=new Date();const year=now.getFullYear();const month=String(now.getMonth()+1).padStart(2,'0');const day=String(now.getDate()).padStart(2,'0');return`${year}-${month}-${day}`;}
function escapeHtml(value){return SB.escapeHtml(value);}
function escapeHtmlAttr(value){return escapeHtml(value);}

let voiceRecorder=null,voiceChunks=[],voiceTimer=null,voiceSecs=0;
async function startOrStopVoiceInput(){
    if(isPublishing){showToast('正在发送，请稍候','error');return;}
    const vb=document.getElementById('mobileEditorVoiceBtn');
    if(voiceRecorder&&voiceRecorder.state==='recording'){voiceRecorder.stop();return;}
    if(window.isSecureContext===false){setEditorStatus('录音需要在 HTTPS 或 localhost 下使用','error',{persistent:true});return;}
    if(!navigator.mediaDevices||!window.MediaRecorder){setEditorStatus('当前浏览器不支持录音，可直接打字','error',{persistent:true});return;}
    try{
        const stream=await navigator.mediaDevices.getUserMedia({audio:true});
        voiceChunks=[];voiceSecs=0;
        let mime='';
        if(MediaRecorder.isTypeSupported('audio/webm;codecs=opus'))mime='audio/webm;codecs=opus';
        else if(MediaRecorder.isTypeSupported('audio/mp4'))mime='audio/mp4';
        voiceRecorder=mime?new MediaRecorder(stream,{mimeType:mime}):new MediaRecorder(stream);
        const renderTimer=()=>{if(vb)vb.style.color='#e74c3c';setEditorStatus(`录音中 ${Math.floor(voiceSecs/60)}:${String(voiceSecs%60).padStart(2,'0')} · 说完再点麦克风停止`,'info',{persistent:true});};
        voiceTimer=setInterval(()=>{voiceSecs+=1;renderTimer();},1000);
        voiceRecorder.ondataavailable=function(e){if(e.data&&e.data.size)voiceChunks.push(e.data);};
        voiceRecorder.onstop=async function(){
            if(voiceTimer){clearInterval(voiceTimer);voiceTimer=null;}
            if(vb){vb.style.color='';vb.classList.remove('is-recording');}
            stream.getTracks().forEach(function(t){t.stop();});
            const mt=voiceRecorder.mimeType||mime||'audio/webm';
            const blob=new Blob(voiceChunks,{type:mt});
            if(blob.size<100){setEditorStatus('录音太短，未识别');return;}
            setEditorStatus('正在把语音转成文字…','info',{persistent:true});
            try{
                const fd=new FormData();
                const ext=mt.indexOf('mp4')>=0?'.m4a':'.webm';
                fd.append('audio',blob,'voice'+ext);
                fd.append('structure','1');
                const csrf=document.querySelector('meta[name="csrf_token"]')?.content||'';
                const resp=await AppHttp.request('/api/agent/transcribe',{method:'POST',headers:csrf?{'X-CSRFToken':csrf}:{},body:fd,acceptErrors:true,silent:true,timeout:0});
                const data=await parseJsonResponse(resp);
                if(!resp.ok||!data.success){throw new Error(data.error||'语音识别失败');}
                const ta=document.getElementById('mobileEditorTextarea');
                if(ta){const add=(data.clean_text||data.raw_text||'').trim();ta.value=(ta.value.trim()?ta.value.trim()+'\n':'')+add;ta.dispatchEvent(new Event('input',{bubbles:true}));}
                saveDraft();updatePublishButton();
                setEditorStatus('已转成文字填入上方，确认后点「记下来/发布」','success');
            }catch(err){setEditorStatus(err.message||'语音转写失败','error',{persistent:true});}
        };
        voiceRecorder.start();renderTimer();
    }catch(err){
        const errName=(err&&err.name)||'';
        let msg='打不开麦克风：'+((err&&err.message)||String(err));
        if(errName==='NotAllowedError'||errName==='SecurityError'){
            msg='麦克风权限未允许：请点击浏览器地址栏左侧的权限图标，允许本站使用麦克风后重试（若由策略禁用请联系管理员）';
        }else if(errName==='NotFoundError'||errName==='DevicesNotFoundError'){
            msg='未检测到可用的麦克风设备，请检查麦克风连接或直接打字输入';
        }else if(errName==='NotReadableError'||errName==='TrackStartError'){
            msg='麦克风正被其他应用占用，请关闭占用麦克风的程序后重试';
        }
        setEditorStatus(msg,'error',{persistent:true});
    }
}
window.MobileEditor={open:openMobileEditor,close:closeMobileEditor,publishPost};})();