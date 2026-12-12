/* Лише відображення серверних даних; без обчислення аналітики чи пріоритетів. */
(() => {
  const mapNode = document.getElementById('farm-map');
  if (mapNode) {
    const message = document.getElementById('map-error');
    const fallback = document.getElementById('map-objects');
    if (!window.L) { message.textContent = 'Картографічна бібліотека недоступна. Використайте таблицю об’єктів.'; if (fallback) fallback.open = true; return; }
    const rows = JSON.parse(mapNode.dataset.markers);
    let tilesUnavailable = false;
    const showMapStatus = () => {
      message.hidden = !tilesUnavailable && rows.length > 0;
      if (fallback) fallback.open = tilesUnavailable;
      message.textContent = tilesUnavailable
        ? 'Тайли OpenStreetMap недоступні або доступ обмежено. Маркери збережено; скористайтеся таблицею об’єктів нижче.'
        : rows.length ? 'Маркери відображають збережені координати.' : 'Немає координат для маркерів; показана оглядова карта України.';
    };
    const map = L.map(mapNode, {zoomAnimation:false, fadeAnimation:false}).setView([49, 32], 6);
    L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
      referrerPolicy:'strict-origin-when-cross-origin',
      maxZoom:19, attribution:'&copy; <a href="https://www.openstreetmap.org/copyright">учасники OpenStreetMap</a>'
    }).on('tileerror', () => { tilesUnavailable = true; showMapStatus(); }).addTo(map);
    const groups = new Map();
    for (const row of rows) { const key = `${row.lat},${row.lon}`; if (!groups.has(key)) groups.set(key, []); groups.get(key).push(row); }
    for (const group of groups.values()) {
      const content = document.createElement('div');
      for (const row of group) { const p = document.createElement('p'); p.textContent = `${row.kind}: ${row.name}. ${row.info}`; content.appendChild(p); }
      const symbols = {'Пасовище':['pasture','▧'],'Поїлка':['water','◉'],'Станція':['station','⌁']};
      const kinds = [...new Set(group.map(r => r.kind))];
      const html = kinds.map(kind => { const [style, glyph] = symbols[kind] || ['pasture','▧']; return `<span class="map-symbol ${style}">${glyph}</span>`; }).join('');
      const icon = L.divIcon({className:'map-symbol-group',html,iconSize:[kinds.length*28,28],iconAnchor:[kinds.length*14,14]});
      L.marker([group[0].lat, group[0].lon], {icon,title:kinds.join(', ')}).bindPopup(content).addTo(map);
    }
    if (rows.length) map.fitBounds(rows.map(r => [r.lat,r.lon]), {maxZoom:15, padding:[25,25]});
    showMapStatus();
    map.zoomControl.setPosition('topleft');
    map.zoomControl.getContainer().querySelector('.leaflet-control-zoom-in').title = 'Збільшити';
    map.zoomControl.getContainer().querySelector('.leaflet-control-zoom-out').title = 'Зменшити';
    map.zoomControl.getContainer().querySelector('.leaflet-control-zoom-in').setAttribute('aria-label','Збільшити');
    map.zoomControl.getContainer().querySelector('.leaflet-control-zoom-out').setAttribute('aria-label','Зменшити');
  }
  const chart = document.getElementById('station-chart');
  if (chart && window.Chart) {
    const points = JSON.parse(chart.dataset.points);
    const numbers = new Intl.NumberFormat('uk-UA', {minimumFractionDigits:2,maximumFractionDigits:2});
    let zone = chart.dataset.timezone || 'UTC';
    try { new Intl.DateTimeFormat('uk-UA',{timeZone:zone}); } catch { zone = 'UTC'; }
    const dates = new Intl.DateTimeFormat('uk-UA',{timeZone:zone,day:'2-digit',month:'2-digit',year:'numeric',hour:'2-digit',minute:'2-digit',hourCycle:'h23',timeZoneName:'shortOffset'});
    new Chart(chart, {type:'line',data:{labels:points.map(p => dates.format(new Date(p.at)).replace('GMT','UTC')), datasets:[{label:chart.dataset.label,data:points.map(p => Number(p.value)),borderColor:'#285943',pointRadius:2}]},options:{locale:'uk-UA',responsive:true,maintainAspectRatio:false,animation:false,plugins:{tooltip:{callbacks:{label:c => numbers.format(c.parsed.y)+' '+(chart.dataset.unit || '')}}},scales:{y:{ticks:{callback:value => numbers.format(value)}},x:{title:{display:true,text:'Час господарства ('+zone+')'},ticks:{maxTicksLimit:6}}}}});
    document.getElementById('chart-error').textContent = points.length ? 'Дані показано без усереднення; час — '+zone+'.' : 'За обраний період придатних даних немає.';
  }
})();
