Sub HideToolsAndWindowMenus
    Dim oModuleCfgMgr As Object
    Dim oModuleIdent As String
    Dim oSettings As Object
    Dim oRoot As Object
    Dim i As Long

    oModuleIdent = "com.sun.star.text.TextDocument"
    oModuleCfgMgr = createUnoService("com.sun.star.ui.ModuleUIConfigurationManagerSupplier") _
                       .getUIConfigurationManager(oModuleIdent)

    oSettings = oModuleCfgMgr.getSettings("private:resource/menubar/menubar", False)
    oRoot = oSettings.getByIndex(0)

    For i = oRoot.Count - 1 To 0 Step -1
        Dim oItem As Object
        oItem = oRoot.getByIndex(i)
        Select Case oItem.Label
            Case "Tools", "Window"
                oRoot.removeByIndex(i)
        End Select
    Next i

    oModuleCfgMgr.replaceSettings("private:resource/menubar/menubar", oSettings)
End Sub