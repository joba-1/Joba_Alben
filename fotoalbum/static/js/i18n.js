// UI strings (de default, en for English browsers). Keep keys short and stable.
const S = {
  de: {
    album: 'Album', page: 'Seite', pages: 'Seiten', photos: 'Fotos', of: 'von',
    arrange: 'Anordnen', done: 'Fertig', undo: 'Rückgängig', feedback: 'Feedback',
    me: 'Ich', logout: 'Abmelden', language: 'Sprache', back: 'Zurück', close: 'Schließen',
    prev: 'Vorheriges', next: 'Nächstes', prevPage: 'Vorherige Seite', nextPage: 'Nächste Seite',
    edit: 'Bearbeiten', save: 'Speichern', cancel: 'Abbrechen', versions: 'Versionen',
    tech: 'Technische Daten', download: 'Original herunterladen', downloadJpeg: 'Als JPEG herunterladen',
    noTitle: 'Ohne Titel', noDescription: 'Noch keine Beschreibung.', addDescription: 'Beschreibung hinzufügen',
    title: 'Titel', description: 'Beschreibung', pageTitle: 'Seitentitel',
    people: 'Personen', place: 'Ort', likely: 'vermutlich', uploadedBy: 'Hochgeladen von',
    taken: 'Aufgenommen', camera: 'Kamera', lens: 'Objektiv', exposure: 'Belichtung', resolution: 'Auflösung',
    fileSize: 'Dateigröße', file: 'Datei', aiModel: 'Beschreibung von',
    comments: 'Kommentare', noComments: 'Noch keine Kommentare.', edited: 'bearbeitet', deleted: 'Nachricht gelöscht',
    describing: '✨ Beschreibung wird erstellt …', otherLang: 'nur auf Englisch vorhanden',
    arrangeBanner: 'Anordnen – Änderungen gelten für alle', insertPage: '+ Seite einfügen',
    deletePage: 'Leere Seite entfernen', movePageUp: 'Seite nach vorn', movePageDown: 'Seite nach hinten',
    moveTo: 'Auf Seite … verschieben', moveEarlier: 'Eine Position früher', moveLater: 'Eine Position später',
    toNewPage: 'Auf neue Seite danach', removePhoto: 'Foto entfernen', whichPage: 'Auf welche Seite?',
    moved: 'Verschoben auf Seite', emptyPage: 'Leere Seite – Fotos hierher ziehen',
    reallyRemove: 'Foto wirklich aus dem Album entfernen? (Alex kann es wiederherstellen.)',
    conflictTitle: 'Inzwischen geändert', conflictText: 'hat diesen Text geändert, während du bearbeitet hast.',
    theirs: 'Deren Fassung', mine: 'Deine Fassung', takeMine: 'Meine übernehmen', keepTheirs: 'Deren behalten',
    mergeHand: 'Von Hand zusammenführen',
    restore: 'Wiederherstellen', current: 'aktuell', restored: 'Wiederhergestellt',
    by: 'von', ai: 'KI', imported: 'Import',
    fbTitle: 'Feedback an Alex', fbIdea: 'Idee', fbProblem: 'Problem', fbQuestion: 'Frage', fbOther: 'Sonstiges',
    fbPlaceholder: 'Was möchtest du Alex sagen?', fbContext: 'Wird mitgeschickt:', send: 'Senden',
    fbThanks: 'Danke! Alex bekommt das per Mail.',
    myDevices: 'Meine Geräte', thisDevice: 'dieses Gerät', lastUsed: 'zuletzt', logoutDevice: 'Abmelden',
    remembered: 'bleibt angemeldet', sessionOnly: 'nur bis Browser-Ende',
    changedBy: 'hat das Album geändert', textChangedBy: 'hat einen Text geändert',
    offline: 'Verbindung unterbrochen – versuche erneut …', error: 'Das hat nicht geklappt',
    nothingToUndo: 'Nichts rückgängig zu machen', movedSince: 'Inzwischen von jemand anderem verschoben',
    pageNotEmpty: 'Seite ist nicht leer', full: 'Vollbild',
    titlePage: 'Fotoalbum', privateNote: 'Privates Album – bitte nicht weitergeben.',
  },
  en: {
    album: 'Album', page: 'Page', pages: 'pages', photos: 'photos', of: 'of',
    arrange: 'Arrange', done: 'Done', undo: 'Undo', feedback: 'Feedback',
    me: 'Me', logout: 'Log out', language: 'Language', back: 'Back', close: 'Close',
    prev: 'Previous', next: 'Next', prevPage: 'Previous page', nextPage: 'Next page',
    edit: 'Edit', save: 'Save', cancel: 'Cancel', versions: 'Versions',
    tech: 'Technical data', download: 'Download original', downloadJpeg: 'Download as JPEG',
    noTitle: 'Untitled', noDescription: 'No description yet.', addDescription: 'Add description',
    title: 'Title', description: 'Description', pageTitle: 'Page title',
    people: 'People', place: 'Place', likely: 'likely', uploadedBy: 'Uploaded by',
    taken: 'Taken', camera: 'Camera', lens: 'Lens', exposure: 'Exposure', resolution: 'Resolution',
    fileSize: 'File size', file: 'File', aiModel: 'Described by',
    comments: 'Comments', noComments: 'No comments yet.', edited: 'edited', deleted: 'Message deleted',
    describing: '✨ Description is being created …', otherLang: 'only available in German',
    arrangeBanner: 'Arrange mode – changes apply for everyone', insertPage: '+ Insert page',
    deletePage: 'Remove empty page', movePageUp: 'Move page forward', movePageDown: 'Move page back',
    moveTo: 'Move to page …', moveEarlier: 'One position earlier', moveLater: 'One position later',
    toNewPage: 'To a new page after this one', removePhoto: 'Remove photo', whichPage: 'Which page?',
    moved: 'Moved to page', emptyPage: 'Empty page – drag photos here',
    reallyRemove: 'Really remove this photo from the album? (Alex can restore it.)',
    conflictTitle: 'Changed meanwhile', conflictText: 'changed this text while you were editing.',
    theirs: 'Their version', mine: 'Your version', takeMine: 'Use mine', keepTheirs: 'Keep theirs',
    mergeHand: 'Merge by hand',
    restore: 'Restore', current: 'current', restored: 'Restored',
    by: 'by', ai: 'AI', imported: 'import',
    fbTitle: 'Feedback to Alex', fbIdea: 'Idea', fbProblem: 'Problem', fbQuestion: 'Question', fbOther: 'Other',
    fbPlaceholder: 'What would you like to tell Alex?', fbContext: 'Sent along:', send: 'Send',
    fbThanks: 'Thanks! Alex gets this by email.',
    myDevices: 'My devices', thisDevice: 'this device', lastUsed: 'last used', logoutDevice: 'Log out',
    remembered: 'stays logged in', sessionOnly: 'until browser closes',
    changedBy: 'changed the album', textChangedBy: 'changed a text',
    offline: 'Connection lost – retrying …', error: 'That did not work',
    nothingToUndo: 'Nothing to undo', movedSince: 'Moved by someone else meanwhile',
    pageNotEmpty: 'Page is not empty', full: 'Fullscreen',
    titlePage: 'Photo album', privateNote: 'Private album – please do not share.',
  },
};

export let lang = 'de';
export function setLang(l) { lang = S[l] ? l : 'de'; document.documentElement.lang = lang; }
export function t(key) { return (S[lang] && S[lang][key]) || S.de[key] || key; }

// Pick a text in the UI language, falling back to the other one. Returns [text, isFallback].
export function pick(obj) {
  if (!obj) return ['', false];
  if (obj[lang]) return [obj[lang], false];
  const other = lang === 'de' ? 'en' : 'de';
  return obj[other] ? [obj[other], true] : ['', false];
}
