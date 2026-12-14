'use strict';
names.axf = ['AXF 解析', '查看已链接固件的变量和函数，按符号地址读取内存或配置采样。'];
let axfPage = 0, axfImage = null, axfSequence = 0;
const axfPageSize = 30;
const hexAddress = n => '0x' + n.toString(16).padStart(8, '0');

async function loadSymbols() {
  const id = $('axf-file').value, sequence = ++axfSequence;
  axfPage = 0;
  axfImage = null;
  renderSymbols();
  if (!id) return;
  $('axf-summary').textContent = '正在读取符号…';
  try {
    const data = await api('axf/' + id);
    if (sequence !== axfSequence) return;
    axfImage = data;
    renderSymbols();
  } catch (error) {
    if (sequence === axfSequence) $('axf-summary').textContent = error.message;
  }
}

function renderSymbols() {
  const output = $('axf-results');
  output.replaceChildren();
  const query = $('axf-search').value.trim().toLowerCase();
  const rows = (axfImage?.symbols || []).filter(s => s.name.toLowerCase().includes(query));
  const start = axfPage * axfPageSize;
  $('axf-prev').disabled = axfPage === 0;
  $('axf-next').disabled = start + axfPageSize >= rows.length;
  $('axf-summary').textContent = !axfImage ? '选择 AXF 或 ELF 文件，可离线解析。'
    : '入口 ' + hexAddress(axfImage.entry) + ' · ' + (rows.length
      ? (start + 1) + '–' + Math.min(start + axfPageSize, rows.length) + ' / ' + rows.length
      : axfImage.symbols.length ? '没有匹配的符号' : '没有可用符号，请加载保留符号表的文件');
  if (!rows.length) return;
  const table = document.createElement('table');
  table.style.width = '100%';
  const head = table.createTHead().insertRow();
  for (const text of ['名称','类别','地址','字节','段','采样类型','操作']) {
    const th = document.createElement('th');
    th.textContent = text;
    th.style.textAlign = 'left';
    head.append(th);
  }
  const body = table.createTBody();
  for (const s of rows.slice(start, start + axfPageSize)) {
    const row = body.insertRow(), address = hexAddress(s.address);
    for (const text of [s.name,s.kind,address,s.size,s.section,s.format || '—'])
      row.insertCell().textContent = text;
    const actions = row.insertCell();
    const memory = document.createElement('button');
    memory.textContent = '内存';
    memory.onclick = () => {
      $('memory-address').value = address;
      $('memory-length').value = Math.min(s.size || 1, 1048576);
      document.querySelector('[data-page="memory"]').click();
    };
    actions.append(memory);
    if (s.kind !== '变量') continue;
    const scope = document.createElement('button');
    scope.textContent = '加到示波器';
    scope.onclick = () => {
      if (status.scope || channels.length >= 10) return toast('请先停止采样并保留一个可用通道', true);
      let format = s.format;
      if (!format) {
        format = window.prompt('无可用标量类型，请按实际变量填写采样类型：' + types.join(' / '));
        if (!format) return;
        if (!types.includes(format) || (s.size && Number(format.slice(1)) / 8 > s.size))
          return toast('类型无效或超过符号大小', true);
      }
      addChannel();
      const ch = channels[channels.length - 1];
      ch.name.value = s.name;
      ch.address.value = address;
      ch.type.value = format;
      document.querySelector('[data-page="scope"]').click();
    };
    actions.append(scope);
  }
  output.append(table);
}

$('axf-file').onchange = loadSymbols;
$('axf-upload').onchange = async () => {
  await upload($('axf-upload'), 'axf-file');
  await loadSymbols();
};
$('axf-search').oninput = () => { axfPage = 0; renderSymbols(); };
$('axf-prev').onclick = () => { axfPage--; renderSymbols(); };
$('axf-next').onclick = () => { axfPage++; renderSymbols(); };
renderSymbols();
