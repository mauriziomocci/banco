"""The pictures of the chapter on the backlog, in the languages of the manual: copy them from E2E_OUT to `docs/`."""
import re
from playwright.sync_api import sync_playwright, expect
from board import EPIC, OUT, SAMPLE, URL, epics, start
# Title, column, priority. The first one is in the hands of a conversation.
WORDS={
    'en': {'epics':['Refunds of the tickets','Validate a ticket offline'],'items':[('Export the sales as CSV','doing','P1'),('Partial refunds','todo','P1'),('Send the receipt again','todo','P2'),('Tickets for groups','backlog','P3'),('Validate a ticket twice in a minute','blocked','P1'),('Search tickets by code','review','P2'),('Health check of the service','done','')],
        'about':'One row for each sale, to open in a spreadsheet:\n\n- the date and the **code** of the ticket\n- the price, with two decimals','talk':['Who reads it wants the semicolon, not the comma.','Then the first row has the names of the columns.']},
    'it': {'epics':['Rimborsi dei biglietti','Validare un biglietto senza rete'],'items':[('Esportare le vendite in CSV','doing','P1'),('Rimborsi parziali','todo','P1'),('Rimandare la ricevuta','todo','P2'),('Biglietti per i gruppi','backlog','P3'),('Un biglietto validato due volte in un minuto','blocked','P1'),('Cercare i biglietti per codice','review','P2'),('Controllo di salute del servizio','done','')],
        'about':'Una riga per ogni vendita, da aprire in un foglio di calcolo:\n\n- la data e il **codice** del biglietto\n- il prezzo, con due decimali','talk':['Chi lo legge vuole il punto e virgola, non la virgola.','Allora la prima riga ha i nomi delle colonne.']},
}
with sync_playwright() as pw:
    expect.set_options(timeout=10000); p,noise,call,pk=start(pw); path=f'projects/{pk}/backlog/'; epics(); p.emulate_media(color_scheme='dark'); p.set_viewport_size({'width':1440,'height':640})
    # Nobody answers at this address: the pictures ask no model.
    call('providers/','POST',{'name':'Nobody','kind':'openai','base_url':'http://localhost:1297/v1','model':'m','is_default':True}); provider=call('providers/')[-1]['id']
    lines=[i['title'] for e in call(path)['epics'] if e['path']==EPIC for g in e['groups'] for i in g['items'] if i['number'] in ('T002','T003')]; call(path,'POST',{'epic':EPIC,'keys':lines,'task':None})
    for language,words in WORDS.items():
        [(SAMPLE/'specs'/folder/'spec.md').write_text(f'# Feature Specification: {title}\n') for folder,title in zip(('001-refunds','002-offline'),words['epics'])]
        made=[call(path,'POST',{'title':title,'state':state,'priority':priority})['items'][0]['id'] for title,state,priority in words['items']]; first=f'{path}{made[0]}/'; call(first,'PATCH',{'description':words['about']}); [call(f'{first}comments/','POST',{'body':body}) for body in words['talk']]
        task=call('tasks/','POST',{'project':pk,'provider':provider,'prompt':''})['id']; call(f'tasks/{task}/','PATCH',{'title':words['items'][0][0]}); call(first,'PATCH',{'task':task,'state':'doing'})
        p.context.add_cookies([{'name':'banco_language','value':language,'url':URL}]); p.goto(URL); p.evaluate("localStorage.removeItem('banco-task')"); p.reload(); p.locator('.welcome').get_by_text('Backlog',exact=True).click()
        expect(p.locator('.backlog .card',has_text=re.compile('|'.join(re.escape(title) for title,*_ in words['items'])))).to_have_count(len(made)); p.mouse.move(5,5); p.screenshot(path=OUT/f'backlog.{language}.png')
        p.locator('.backlog .card',has_text=words['items'][0][0]).click(); expect(p.locator('dialog.sheet .talked li')).to_have_count(2); p.screenshot(path=OUT/f'backlog-card.{language}.png')
        p.keyboard.press('Escape'); [call(f'{path}{key}/','DELETE') for key in made]; call(f'tasks/{task}/','PATCH',{'archived':True})
    print('failed:',noise)
