/* FilamentHub additive codes are separate from visual_settings. No database fields are added. */
(function(global){
  'use strict';
  const entries=[
    ['carbon_fiber','Углеродное волокно','fibers','carbon','Матовая шероховатость и короткое углеродное волокно'],
    ['glass_fiber','Стекловолокно','fibers','glass','Более крупный неровный рельеф со стеклянными микробликами'],
    ['aramid_fiber','Арамидное волокно','fibers','fibers','Тёплые тонкие волокнистые включения'],
    ['basalt_fiber','Базальтовое волокно','fibers','fibers','Тёмное минеральное волокно и мелкий рельеф'],
    ['natural_fiber','Натуральное волокно','fibers','fibers','Неравномерные органические волокна'],
    ['wood','Древесное наполнение','natural','wood','Мелкая неоднородная древесная мука'],
    ['bamboo','Бамбук','natural','wood','Короткие вытянутые светлые включения'],
    ['cork','Пробка','natural','wood','Округлая неоднородная крошка и пористая фактура'],
    ['metal_powder','Металлический порошок','mineral','metallic','Рассеянные металлические микрограни'],
    ['mineral','Минеральный наполнитель','mineral','stone','Неравномерное минеральное зерно'],
    ['ceramic','Керамика','mineral','stone','Мелкая матовая керамическая фракция'],
    ['glass_beads','Стеклянные микросферы','mineral','microspheres','Светлые округлые включения с бликом'],
    ['debinding_metal','Металл для дебайндинга','functional',null,'Состав сам по себе не определяет вид поверхности'],
    ['carbon_nanotubes','Углеродные нанотрубки','carbon','carbonaceous','Тёмная тонкая углеродная фактура'],
    ['carbon_black','Технический углерод','carbon','carbonaceous','Ровная тёмная матовая поверхность'],
    ['graphene','Графен','carbon','carbonaceous','Тонкая углеродная фактура с мягким блеском'],
    ['phosphor','Люминофор','functional',null,'Послесвечение задаётся отдельным эффектом'],
    ['tungsten_fill','Вольфрамовый наполнитель','functional',null,'Внешний вид зависит от конкретной рецептуры'],
    ['bismuth_fill','Висмутовый наполнитель','functional',null,'Внешний вид зависит от конкретной рецептуры'],
    ['hollow_spheres','Полые микросферы','mineral','microspheres','Матовые светлые округлые включения'],
    ['ptfe','ПТФЭ','mineral','particles','Мелкие светлые частицы'],
    ['active_foaming_agent','Вспенивающая добавка','functional',null,'Результат вспенивания зависит от процесса печати'],
    ['flame_retardant_additives','Антипирены','functional',null,'Нет достоверного видимого признака'],
    ['uv_stabilizers_hals','УФ-стабилизаторы / HALS','functional',null,'Нет достоверного видимого признака'],
    ['impact_modifiers','Модификаторы ударопрочности','functional',null,'Нет достоверного видимого признака'],
    ['compatibilizers','Совместители','functional',null,'Нет достоверного видимого признака'],
    ['chain_extenders','Удлинители цепи','functional',null,'Нет достоверного видимого признака'],
    ['nucleating_agents','Нуклеирующие агенты','functional',null,'Нет достоверного видимого признака'],
    ['antioxidants_heat_stabilizers','Антиоксиданты / термостабилизаторы','functional',null,'Нет достоверного видимого признака'],
    ['antimicrobial_additives','Антимикробные добавки','functional',null,'Нет достоверного видимого признака'],
    ['laser_marking_additives','Добавки для лазерной маркировки','functional',null,'Нет достоверного видимого признака']
  ];
  const unquantified=new Set(['uv_stabilizers_hals','impact_modifiers','compatibilizers','chain_extenders','nucleating_agents','antioxidants_heat_stabilizers','antimicrobial_additives','laser_marking_additives','active_foaming_agent']);
  const additives=entries.map(([code,label,group,effect,description])=>({code,label,group,effect,description,visible:!!effect,quantified:!unquantified.has(code)}));
  const groups=[['fibers','Волокна'],['natural','Природные'],['mineral','Минеральные и металлические'],['carbon','Углеродные'],['functional','Функциональные']].map(([id,label])=>({id,label}));
  const decorative=['metallic','luminescent','glitter','pearlescent','color_shift','fluorescent','uv_reactive','photochromic','stone'];
  const byCode=Object.fromEntries(additives.map(item=>[item.code,item]));
  function normalize(list){return (Array.isArray(list)?list:[]).filter(item=>item&&typeof item.code==='string').map(item=>({code:item.code,content_percent:item.content_percent===null||item.content_percent===undefined?null:Number(item.content_percent),content_basis:item.content_basis==='weight'||item.content_basis==='volume'?item.content_basis:null}));}
  const sourceLabels={"carbon_fiber": "Углеродное волокно", "glass_fiber": "Стекловолокно", "aramid_fiber": "Арамидное волокно", "basalt_fiber": "Базальтовое волокно", "natural_fiber": "Натуральное волокно", "wood": "Древесная мука", "bamboo": "Бамбуковое волокно", "cork": "Пробка", "metal_powder": "Металлический порошок", "mineral": "Минеральный наполнитель", "ceramic": "Керамический наполнитель", "glass_beads": "Стеклянные микросферы", "debinding_metal": "Металл под дебиндинг и спекание", "carbon_nanotubes": "Углеродные нанотрубки", "carbon_black": "Технический углерод", "graphene": "Графен", "phosphor": "Люминофор", "tungsten_fill": "Вольфрамовый порошок", "bismuth_fill": "Порошок висмута", "hollow_spheres": "Полые микросферы", "ptfe": "ПТФЭ", "active_foaming_agent": "Вспенивающий агент", "flame_retardant_additives": "Антипирены", "uv_stabilizers_hals": "УФ-стабилизаторы / HALS", "impact_modifiers": "Модификаторы ударной вязкости", "compatibilizers": "Компатибилизаторы", "chain_extenders": "Удлинители цепи / модификаторы IV", "nucleating_agents": "Нуклеирующие / осветляющие агенты", "antioxidants_heat_stabilizers": "Антиоксиданты / термостабилизаторы", "antimicrobial_additives": "Антимикробные добавки", "laser_marking_additives": "Добавки для лазерной маркировки"};
  for(const item of additives)item.label=sourceLabels[item.code]||item.label;
  global.FHMaterialProfiles={additives,groups,decorative,byCode,normalize,derive:list=>[...new Set(list.map(item=>byCode[item.code]?.effect).filter(Boolean))],metadata:{additiveCodes:additives.map(x=>x.code),decorativeEffects:decorative,nonvisualAdditives:additives.filter(x=>!x.visible).map(x=>x.code)}};
})(window);
