function(Param: string): string;
// Najde třídy, ve kterých existuje záznam s daným ic,u.
// Param: "<ic,u>;<třída1>;<třída2>;…"  Výsledek: třídy oddělené středníkem; chybné třídy jako "!třída".
var
  SL: TStringList;
  i: integer;
  ID, R: string;
begin
  R := '';
  SL := TStringList.Create;
  try
    SL.Text := ReplaceStr(Param, ';', #13#10, true, false);
    ID := SL.Strings[0];
    i := 1;
    while i < SL.Count do begin
      try
        if AppServer.ExistDBKeyValue(SourceName, rmPrimary, SL.Strings[i], ID, ftID) then
          R := R + SL.Strings[i] + ';';
      except
        R := R + '!' + SL.Strings[i] + ';';
      end;
      i := i + 1;
    end;
  finally
    SL.Free;
  end;
  Result := R;
end.
