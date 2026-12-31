"""Build a per-user x64 Windows Installer package with CPython 3.12."""
from pathlib import Path
from importlib.metadata import distribution
import sys
import uuid
import shutil
import msilib as m
from msilib import schema, sequence

VERSION='0.2.8'
UPGRADE='{6D476A3F-743F-4CEF-9D6C-B1F5D574E87D}'
ROOT=Path(__file__).resolve().parents[1]
SOURCE=ROOT/'dist'/'TapeCut'
MSI=ROOT/'dist'/f'TapeCut-{VERSION}-windows-x64.msi'
PACKAGED_MODELS=('_internal/rapidocr_onnxruntime/models/','_internal/onnxruntime/datasets/')

def guid(name):
    return '{'+str(uuid.uuid5(uuid.UUID(UPGRADE),name)).upper()+'}'

def notices():
    dest=SOURCE/'Notices'
    dest.mkdir(exist_ok=True)
    shutil.copyfile(Path(sys.base_prefix)/'LICENSE.txt',dest/'Python.txt')
    for name in ['numpy','Pillow','imageio-ffmpeg','av','pyinstaller']:
        package=distribution(name)
        for f in package.files:
            if any(k in f.name.lower() for k in ('license','copying','notice')) and '.dist-info' in str(f):
                target=dest/name/Path(*f.parts[1:])
                target.parent.mkdir(parents=True,exist_ok=True)
                shutil.copyfile(package.locate_file(f),target)
    (dest/'Components.txt').write_text(
        'This build includes the Python runtime and components listed in requirements.txt.\n'
        'FFmpeg is included as a separate executable from imageio-ffmpeg.\n'
        'See https://ffmpeg.org/ and https://github.com/imageio/imageio-ffmpeg for sources and build information.\n'
        'PyAV wheels and source: https://github.com/PyAV-Org/PyAV\n')

class Cabinet(m.CAB):
    def gen_id(self,file):
        return super().gen_id(file[:55])

def file_version(path):
    """The version and language Windows reads from a program file, or (None, None).

    The installer compares the version in its file list with the file on disk. A
    DLL listed with no version loses to the same DLL already installed, and
    Windows then skips its whole component: 0.2.7, upgraded from 0.2.6, came out
    without python312.dll and 50 other files. So every file that carries a
    version is listed with it.
    """
    import ctypes
    from ctypes import wintypes
    api=ctypes.WinDLL('version.dll')
    size=api.GetFileVersionInfoSizeW(str(path),None)
    if not size:return None,None
    data=ctypes.create_string_buffer(size)
    if not api.GetFileVersionInfoW(str(path),0,size,data):return None,None
    found=ctypes.c_void_p()
    length=wintypes.UINT()
    if not api.VerQueryValueW(data,'\\',ctypes.byref(found),ctypes.byref(length)) or length.value<16:
        return None,None
    fixed=ctypes.cast(found,ctypes.POINTER(wintypes.DWORD*4)).contents  # signature, struct version, file version high, low
    high,low=fixed[2],fixed[3]
    version=f'{high>>16}.{high&0xFFFF}.{low>>16}.{low&0xFFFF}'
    language=0
    if api.VerQueryValueW(data,'\\VarFileInfo\\Translation',ctypes.byref(found),ctypes.byref(length)) and length.value>=2:
        language=ctypes.cast(found,ctypes.POINTER(wintypes.WORD)).contents.value
    return version,str(language)

def build():
    if not m.AMD64 or not (SOURCE/'TapeCut.exe').is_file():raise RuntimeError('Build x64 TapeCut first.')
    notices()
    db=m.init_database(str(MSI),schema,'TapeCut',guid('product-'+VERSION),VERSION,'TapeCut')
    # Everything goes into the user's own folders, so say that no administrator
    # approval is needed. Without this Windows asks for it on every install. Word
    # count 2 is the usual packaging; adding 8 is the no-approval mark.
    summary=db.GetSummaryInformation(20)
    summary.SetProperty(m.PID_WORDCOUNT,2|8)
    summary.Persist()
    for table in sequence.tables:
        rows=[row for row in getattr(sequence,table) if row[2]>0]
        # Remove an older TapeCut before anything is written, not at the end.
        # Versions up to 0.2.5 were installed with administrator rights, and 0.2.6,
        # which wrote its files first, could not replace theirs: it left a 0-byte
        # TapeCut.exe and still reported success. Removing first means the new
        # files go into an empty folder. 1450 is between InstallValidate (1400)
        # and InstallInitialize (1500).
        rows=[(name,condition,1450) if name=='RemoveExistingProducts' else (name,condition,order)
              for name,condition,order in rows]
        m.add_data(db,table,rows)
    m.add_data(db,'Property',[('UpgradeCode',UPGRADE),('INSTALLLEVEL','1'),('ARPNOMODIFY','1'),
                              # Write every file on an update, whatever is on disk: a second guard
                              # against a skipped component (see file_version).
                              ('REINSTALLMODE','amus'),
                              ('SecureCustomProperties','PREVIOUSVERSION')])
    m.add_data(db,'Upgrade',[(UPGRADE,None,VERSION,None,1,None,'PREVIOUSVERSION')])
    cab=Cabinet('payload.cab')
    root=m.Directory(db,cab,None,str(SOURCE),'TARGETDIR','SourceDir')
    local=m.Directory(db,cab,root,'','LocalAppDataFolder','.')
    programs=m.Directory(db,cab,local,'','PROGRAMS','Programs')
    app=m.Directory(db,cab,programs,'','INSTALLDIR','TapeCut')
    m.Directory(db,cab,root,'','ProgramMenuFolder','.')
    feature=m.Feature(db,'Main','TapeCut','Home movie review',1)
    program=[]  # the installer's name for TapeCut.exe, filled in by add()
    def add(directory,path):
        entries=sorted(path.iterdir())
        for item in entries:
            if item.is_dir():continue
            relative=item.relative_to(SOURCE).as_posix()
            # Models that come with a package (RapidOCR's text readers, ONNX Runtime's
            # samples) are expected; any other model or video is a mistake, such as the
            # owner's downloaded models or a recording.
            packaged_model=item.suffix.lower()=='.onnx' and relative.startswith(PACKAGED_MODELS)
            if (item.suffix.lower() in ('.mpg','.mpeg','.mp4','.tapecut','.npz','.onnx','.mkv')
                    and not packaged_model) or item.is_symlink():
                raise ValueError(f'Unexpected build content: {relative}')
            token=guid(item.relative_to(SOURCE).as_posix())
            component='C'+token[1:-1].replace('-','')
            directory.start_component(component,feature,0,keyfile=item.name,uuid=token)
            version,language=file_version(item)
            fileid=directory.add_file(item.name,version=version,language=language)
            if item==SOURCE/'TapeCut.exe':
                program.append(fileid)
                m.add_data(db,'Shortcut',[('TapeCutLink','ProgramMenuFolder','TapeCut',component,
                           '[#'+fileid+']',None,'Review and export home movies',None,None,None,1,'INSTALLDIR')])
        for item in entries:
            if not item.is_dir():continue
            if item.is_symlink() or item.name in ('reviews','.git'):raise ValueError(item)
            short=directory.make_short(item.name)
            sub=m.Directory(db,cab,directory,item.name,'D'+str(len(m._directories)),short+'|'+item.name)
            add(sub,item)
    add(app,SOURCE)
    # The installer has no finish page, so a tester could not tell when it was
    # done. Start TapeCut after a new install or an update; it then says it is
    # installed (event_first.installed_message). Type 210 starts an installed
    # program and does not wait for it or mind how it ends. Not after a repair or
    # removal (NOT Installed), nor in a silent install (UILevel 2), which is how
    # an unattended update is run. 6800 is after the install is finished (6600).
    m.add_data(db,'CustomAction',[('StartTapeCut',210,program[0],'--installed '+VERSION)])
    m.add_data(db,'InstallExecuteSequence',[('StartTapeCut','NOT Installed AND UILevel>2',6800)])
    cab.commit(db)
    db.Commit()
    print(MSI, len(cab.files),'files')

if __name__=='__main__':build()
