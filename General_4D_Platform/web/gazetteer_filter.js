// Pure filter: never change source names, hierarchy or link targets.
export function filterTree(nodes, value){
 const words=value.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean);
 const visit=(n,parent='')=>{const label=[parent,n.name,n.map_sheet,n.study].filter(Boolean).join(' ').toLocaleLowerCase();if(words.every(w=>label.includes(w)))return n;const children=(n.children||[]).map(c=>visit(c,label)).filter(Boolean);return children.length?{...n,children}:null;};
 return nodes.map(n=>visit(n)).filter(Boolean);
}
export const unitCount=nodes=>nodes.reduce((n,x)=>n+Number(x.kind==='source_unit')+unitCount(x.children||[]),0);
