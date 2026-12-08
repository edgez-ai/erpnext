import {App,applyDocumentTheme,applyHostStyleVariables} from '@modelcontextprotocol/ext-apps';
import {startViewer} from './viewer.js';

const app=new App({name:'EdgeZ Finance transactions',version:'0.1.0'});
startViewer(app,document);
function context(){
  const value=app.getHostContext();
  if(value?.theme)applyDocumentTheme(value.theme);
  if(value?.styles?.variables)applyHostStyleVariables(value.styles.variables);
}
app.addEventListener('hostcontextchanged',context);
try{await app.connect();context();}
catch{document.getElementById('status').textContent='Unable to connect. Open this viewer from the authenticated EdgeZ Finance connection.';}
