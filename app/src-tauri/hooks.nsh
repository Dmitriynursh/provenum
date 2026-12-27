; Дополнения к установщику Tauri. Папка проектов человека (Документы\Provenum) не удаляется никогда.
!macro NSIS_HOOK_PREUNINSTALL
  ; галочка «удалить данные»: ключ модели и пароли баз из хранилища Windows, пока ядро ещё на месте
  ${If} $UpdateMode <> 1
  ${AndIf} $DeleteAppDataCheckboxState = 1
    nsExec::Exec '"$INSTDIR\core\python\python.exe" -m analyst.service.forget'
    Pop $0
  ${EndIf}
!macroend

!macro NSIS_HOOK_POSTUNINSTALL
  ${If} $UpdateMode <> 1
    ; Tauri без галочки «удалить данные» оставляет запись о папке установки
    DeleteRegKey HKCU "${MANUPRODUCTKEY}"
    DeleteRegKey /ifempty HKCU "${MANUKEY}"
    RMDir "$LOCALAPPDATA\${BUNDLEID}" ; только если пуста
    ${If} $DeleteAppDataCheckboxState = 1
      SetShellVarContext current
      RMDir /r "$APPDATA\${PRODUCTNAME}" ; настройки программы (src/analyst/service/paths.py)
    ${EndIf}
  ${EndIf}
!macroend
