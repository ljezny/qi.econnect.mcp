function(Param: string): string;
// Doplní napojení formuláře, které při založení formuláře v klientovi dělá systémové makro
// "(0) Napojení nové programové funkce" (16061,10) a "Po uložení Použitého datového řezu" (6240355,10).
// Param: "<id formuláře>|<id DSPF hlavního datového řezu>"  (id ve tvaru ic,u)
// Každý krok se provede jen tehdy, když ještě chybí. Vrací seznam provedených kroků.
var
  P, SL: TStringList;
  PF, DSPF, Root, Sync, Res: string;
begin
  Res := '';
  P := TStringList.Create;
  SL := TStringList.Create;
  try
    try
      P.Text := ReplaceStr(Param, '|', #13#10, true, false);
      PF := P.Strings[0];
      DSPF := P.Strings[1];

      // 1) kořen použitých datových řezů: vazba 110,0 mezi 900,0 a formulářem
      Root := AppServer.GetDBLinkKeyValue(SourceName, rmPrimary, '110,0', '900,0', PF);
      if Root = '' then begin
        SL.Clear;
        SL.Values['ic_a'] := '900';
        SL.Values['u_a'] := '0';
        SL.Values['ic_b'] := LByID(PF);
        SL.Values['u_b'] := RByID(PF);
        AppServer.InsertDBRecord(SourceName, '', '110,0', False, SL);
        Root := SL.Values['ic'] + ',' + SL.Values['u'];
        Res := Res + 'kořen DSPF ' + Root + '; ';
      end else
        Res := Res + 'kořen DSPF existoval ' + Root + '; ';

      // 2) synchronizace hlavního datového řezu pod kořen (2162,0), stejně jako makro 6240355,10
      Sync := AppServer.GetDBLinkKeyValue(SourceName, rmPrimary, '2162,0', Root, DSPF);
      if Sync = '' then begin
        SL.Clear;
        SL.Values['ic_a'] := LByID(Root);
        SL.Values['u_a'] := RByID(Root);
        SL.Values['ic_b'] := LByID(DSPF);
        SL.Values['u_b'] := RByID(DSPF);
        AppServer.InsertDBRecord(SourceName, '', '2162,0', False, SL);
        Res := Res + 'synchronizace ' + SL.Values['ic'] + ',' + SL.Values['u'] + '; ';
      end else
        Res := Res + 'synchronizace existovala ' + Sync + '; ';

      // 3) zařazení do stromu programových funkcí pod "nové, doposud nezařazené funkce" (825855,10)
      if AppServer.GetDBLinkKeyValue(SourceName, rmPrimary, '112,0', '825855,10', PF) = '' then begin
        SL.Clear;
        SL.Values['ic_a'] := '825855';
        SL.Values['u_a'] := '10';
        SL.Values['ic_b'] := LByID(PF);
        SL.Values['u_b'] := RByID(PF);
        AppServer.InsertDBRecord(SourceName, '', '112,0', False, SL);
        Res := Res + 'strom PF ' + SL.Values['ic'] + ',' + SL.Values['u'] + '; ';
      end else
        Res := Res + 'strom PF existoval; ';

      // 4) základní profil formuláře (2126,0 → 2500,0)
      if AppServer.GetDBLinkKeyValue(SourceName, rmPrimary, '2126,0', PF, '2500,0') = '' then begin
        SL.Clear;
        SL.Values['ic_a'] := LByID(PF);
        SL.Values['u_a'] := RByID(PF);
        SL.Values['ic_b'] := '2500';
        SL.Values['u_b'] := '0';
        SL.Values['2506,0'] := '0';
        SL.Values['2507,0'] := '1';
        AppServer.InsertDBRecord(SourceName, '', '2126,0', False, SL);
        Res := Res + 'profil ' + SL.Values['ic'] + ',' + SL.Values['u'] + '; ';
      end else
        Res := Res + 'profil existoval; ';

      if InTransaction(SourceName) then
        CommitTran(SourceName);
    except
      if InTransaction(SourceName) then
        RollbackTran(SourceName);
      raise;
    end;
  finally
    SL.Free;
    P.Free;
  end;
  Result := Res;
end.
